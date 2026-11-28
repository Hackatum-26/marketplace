"""One validator for requirements, offers and intake (app.validation)."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import MOCK_PRINCIPAL
from app.main import app
from app.repository import MockRepository
from app.routers.offers import _check_against_taxonomy
from app.schemas import GeoPoint, ItemSpec, MaterialRequirement, Offer, Quantity, Unit
from app.validation import (
    clean_offer,
    clean_requirement,
    offer_problems,
    offer_warnings,
    requirement_problems,
    spec_problems,
)

ORG = MOCK_PRINCIPAL.org_id


def _spec(category="steel.rebar", attributes=None, country="IN") -> ItemSpec:
    return ItemSpec(
        id=uuid4(),
        taxonomy_version="1.1.0",
        category=category,
        attributes=attributes or {},
        quantity=Quantity(value=100, unit=Unit.KG),
        country_code=country,
    )


def _req(category="steel.rebar", unit=Unit.KG, attributes=None, country="IN", spec_country=None):
    return MaterialRequirement(
        id=uuid4(),
        org_id=ORG,
        country_code=country,
        item_spec=_spec(category, attributes, spec_country or country),
        quantity_required=Quantity(value=100, unit=unit),
        location=GeoPoint(lat=18.9, lon=72.8),
    )


def _offer(category="steel.rebar", unit=Unit.KG, attributes=None, country="IN"):
    return Offer(
        id=uuid4(),
        org_id=uuid4(),
        country_code=country,
        item_spec=_spec(category, attributes, country),
        quantity_available=Quantity(value=100, unit=unit),
        pickup_location=GeoPoint(lat=18.9, lon=72.8),
    )


def codes(problems: list[str]) -> set[str]:
    return {p.split(":")[0] for p in problems}


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({"category": "steel_rebar"}, "unknown_category"),
        ({"unit": Unit.PCS}, "unit_mismatch"),
        ({"attributes": {"diameter": 12}}, "unknown_attribute"),
        ({"attributes": {"diameter_mm": "twelve"}}, "bad_type"),
        ({"attributes": {"grade": "Fe999"}}, "bad_enum"),
        ({"spec_country": "DE"}, "country_mismatch"),
        ({"country": "FR", "spec_country": "FR"}, "unknown_country"),
    ],
)
def test_requirement_problems(kwargs, expected):
    assert expected in codes(requirement_problems(_req(**kwargs)))


def test_unknown_category_suggests_the_closest():
    [problem] = requirement_problems(_req(category="tmt bar"))
    assert "closest: steel.rebar" in problem


def test_missing_required_attributes_never_reject():
    # A charity can ask for "any rebar"; a dealer can list without details.
    assert requirement_problems(_req(attributes={})) == []
    assert offer_problems(_offer(attributes={})) == []
    assert "missing_required" in codes(offer_warnings(_offer(attributes={})))
    assert offer_warnings(_offer(attributes={"diameter_mm": 12})) == []


def test_cleaning_fixes_spelling_before_validation():
    req = clean_requirement(_req(attributes={"Diameter MM": "12 mm", "grade": "fe500"}))
    assert req.item_spec.attributes == {"diameter_mm": 12, "grade": "Fe500"}
    assert requirement_problems(req) == []
    offer = clean_offer(_offer(attributes={"diameter_mm": "16"}))
    assert offer.item_spec.attributes == {"diameter_mm": 16}


def test_new_taxonomy_categories_validate():
    assert spec_problems("pipe.pvc", Unit.M, {"diameter_mm": 110}, country="DE") == []
    assert "missing_required" in codes(spec_problems("pipe.pvc", Unit.M, {}, country="DE"))


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch) -> TestClient:
    repo = MockRepository()
    import app.routers.requirements as requirements_router

    monkeypatch.setattr(requirements_router, "get_repository", lambda: repo)
    return TestClient(app)


def test_batch_rejects_invalid_and_stores_valid_in_order(client):
    bad = _req(category="cement")  # not a taxonomy key
    good = _req(attributes={"grade": "fe500"})
    body = {"requirements": [bad.model_dump(mode="json"), good.model_dump(mode="json")]}
    results = client.post("/v1/requirements:batch", json=body).json()["results"]
    assert [r["id"] for r in results] == [str(bad.id), str(good.id)]
    assert results[0]["status"] == "rejected"
    assert results[0]["error"]["code"] == "invalid_item_spec"
    assert results[0]["error"]["details"]["problems"][0]["code"] == "unknown_category"
    assert results[1]["status"] == "created"


def test_stored_requirement_is_the_cleaned_one(client):
    req = _req(attributes={"grade": "fe500"})
    client.post("/v1/requirements:batch", json={"requirements": [req.model_dump(mode="json")]})
    [stored] = client.get("/v1/requirements").json()["requirements"]
    assert stored["item_spec"]["attributes"] == {"grade": "Fe500"}


def test_offer_endpoint_check_lists_every_problem():
    with pytest.raises(HTTPException) as exc:
        _check_against_taxonomy(_offer(unit=Unit.PCS, attributes={"grade": "Fe999"}))
    assert exc.value.status_code == 422
    detail = exc.value.detail
    assert isinstance(detail, str)  # the web app shows it as text
    assert "unit_mismatch" in detail and "bad_enum" in detail
    assert "missing_required" not in detail  # a warning, not an error


def test_valid_offer_passes():
    _check_against_taxonomy(_offer(attributes={"diameter_mm": 12, "grade": "Fe500"}))


def test_dealer_form_offer_without_attributes_passes():
    # Dealer.tsx sends `attributes: {}` when the category is picked by hand.
    _check_against_taxonomy(_offer(category="brick.clay.solid", unit=Unit.PCS, attributes={}))
