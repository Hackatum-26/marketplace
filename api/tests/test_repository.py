"""MockRepository on the real fixtures in contract/fixtures/offers.json.

The clock is pinned so the fixture expiry dates stay valid whenever this runs.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import MOCK_PRINCIPAL
from app.main import app
from app.repository import MockRepository
from app.schemas import GeoPoint, ItemSpec, MaterialRequirement, Quantity, Unit

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
ORG = MOCK_PRINCIPAL.org_id
COLABA = GeoPoint(lat=18.9067, lon=72.8147)

# Fixture offer ids (see contract/fixtures/offers.json)
CEMENT_DADAR = UUID("0f000000-0000-4000-8000-000000000001")
CEMENT_DONATION_BANDRA = UUID("0f000000-0000-4000-8000-000000000002")
CEMENT_GRADE_43 = UUID("0f000000-0000-4000-8000-000000000003")
CEMENT_PUNE = UUID("0f000000-0000-4000-8000-000000000004")


def _cement_requirement(kg: float = 500, org_id: str = ORG) -> MaterialRequirement:
    return MaterialRequirement(
        id=uuid4(),
        org_id=UUID(org_id),
        country_code="IN",
        item_spec=ItemSpec(
            id=uuid4(),
            taxonomy_version="1.0.0",
            category="cement.opc",
            attributes={"grade": "53"},
            quantity=Quantity(value=kg, unit=Unit.KG),
            country_code="IN",
        ),
        quantity_required=Quantity(value=kg, unit=Unit.KG),
        location=COLABA,
    )


@pytest.fixture
def repo() -> MockRepository:
    return MockRepository(clock=lambda: NOW)


def test_fixtures_load(repo):
    assert len(repo.list_offers(country_code="IN")) == 10
    assert len(repo.list_offers(country_code="DE")) == 6
    assert repo.list_offers(country_code="FR") == []


def test_german_fixtures_match_within_munich_radius(repo):
    munich = GeoPoint(lat=48.1374, lon=11.5755)
    req = MaterialRequirement(
        id=uuid4(),
        org_id=UUID(ORG),
        country_code="DE",
        item_spec=ItemSpec(
            id=uuid4(),
            taxonomy_version="1.0.0",
            category="cement.opc",
            quantity=Quantity(value=500, unit=Unit.KG),
            country_code="DE",
        ),
        quantity_required=Quantity(value=500, unit=Unit.KG),
        location=munich,
    )
    repo.upsert_requirements([req], org_id=ORG)
    matched = {m.offer_id for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    # Pasing is in, the Nuremberg depot (~150 km) is outside the 75 km DE radius
    assert matched == {UUID("0f000000-0000-4000-8000-000000000011")}


def test_upsert_is_idempotent(repo):
    req = _cement_requirement()
    assert repo.upsert_requirements([req], org_id=ORG)[0].status == "created"
    assert repo.upsert_requirements([req], org_id=ORG)[0].status == "unchanged"
    changed = req.model_copy(update={"priority": 3})
    assert repo.upsert_requirements([changed], org_id=ORG)[0].status == "updated"


def test_upsert_rejects_other_orgs_requirement(repo):
    req = _cement_requirement(org_id=str(uuid4()))
    [result] = repo.upsert_requirements([req], org_id=ORG)
    assert result.status == "rejected"
    assert result.error.code == "org_mismatch"


def test_matches_filter_fixture_offers(repo):
    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    matched = {m.offer_id for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    # grade 43 fails attributes, Pune fails radius, other categories fail category
    assert matched == {CEMENT_DADAR, CEMENT_DONATION_BANDRA}


def test_other_org_cannot_see_requirement(repo):
    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    with pytest.raises(HTTPException) as exc:
        repo.list_matches(str(req.id), org_id=str(uuid4()), limit=20)
    assert exc.value.status_code == 404


def test_unknown_ids_404(repo):
    for call in (
        lambda: repo.list_matches("not-a-uuid", org_id=ORG, limit=20),
        lambda: repo.list_matches(str(uuid4()), org_id=ORG, limit=20),
        lambda: repo.reserve_match(str(uuid4()), Quantity(value=1, unit=Unit.KG), org_id=ORG),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404


def test_reserve_flow_fulfils_requirement(repo):
    req = _cement_requirement(kg=500)
    repo.upsert_requirements([req], org_id=ORG)

    # 1. Reserve the whole 250 kg donation.
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    donation = matches[CEMENT_DONATION_BANDRA]
    assert donation.quantity_matched.value == 250
    reserved = repo.reserve_match(str(donation.id), Quantity(value=250, unit=Unit.KG), org_id=ORG)
    assert reserved.status == "reserved"
    assert reserved.offer.status == "reserved"  # nothing left on it

    # 2. Re-list: donation is gone, Dadar now only needs to cover the other 250.
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    assert set(matches) == {CEMENT_DADAR}
    assert matches[CEMENT_DADAR].quantity_matched.value == 250

    # 3. Reserve that; requirement is fulfilled and gets no more matches.
    repo.reserve_match(str(matches[CEMENT_DADAR].id), Quantity(value=250, unit=Unit.KG), org_id=ORG)
    assert repo._requirements[req.id].status == "fulfilled"
    assert repo.list_matches(str(req.id), org_id=ORG, limit=20) == []


def test_reserve_conflicts(repo):
    req = _cement_requirement(kg=500)
    repo.upsert_requirements([req], org_id=ORG)
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    donation = matches[CEMENT_DONATION_BANDRA]

    def status_of(qty: float, mid=donation.id, unit=Unit.KG) -> int:
        with pytest.raises(HTTPException) as exc:
            repo.reserve_match(str(mid), Quantity(value=qty, unit=unit), org_id=ORG)
        return exc.value.status_code

    assert status_of(300) == 409  # donation only has 250
    assert status_of(0) == 409
    assert status_of(1, unit=Unit.M2) == 409  # wrong dimension

    repo.reserve_match(str(donation.id), Quantity(value=100, unit=Unit.KG), org_id=ORG)
    assert status_of(50) == 409  # same match twice


def test_end_to_end_over_http(monkeypatch):
    """The demo loop through the real routes: post requirement → matches → reserve."""
    repo = MockRepository(clock=lambda: NOW)
    import app.routers.matches as matches_router
    import app.routers.requirements as requirements_router

    monkeypatch.setattr(requirements_router, "get_repository", lambda: repo)
    monkeypatch.setattr(matches_router, "get_repository", lambda: repo)
    client = TestClient(app)

    req = _cement_requirement(kg=250)
    body = {"requirements": [req.model_dump(mode="json")]}
    assert (
        client.post("/v1/requirements:batch", json=body).json()["results"][0]["status"] == "created"
    )

    res = client.get(f"/v1/requirements/{req.id}/matches")
    assert res.status_code == 200
    matches = res.json()["matches"]
    assert matches and all(m["reasons"] for m in matches)

    top = matches[0]
    res = client.post(
        f"/v1/matches/{top['id']}/reserve", json={"quantity": {"value": 250, "unit": "kg"}}
    )
    assert res.status_code == 200
    assert res.json()["status"] == "reserved"
    assert client.get(f"/v1/requirements/{req.id}/matches").json()["matches"] == []


# --------------------------------------------------------------------------
# Change feed
# --------------------------------------------------------------------------


def _all_changes(repo, org=ORG, since=None):
    out = []
    while True:
        page = repo.get_changes(since=since, org_id=org, limit=4)
        out += page.changes
        since = page.next_cursor
        if not page.has_more:
            return out, since


def test_initial_snapshot_contains_all_offers(repo):
    changes, _ = _all_changes(repo)
    assert [c.entity for c in changes] == ["offer"] * 16
    assert all(c.op == "create" and c.payload for c in changes)


def test_cursor_resumes_where_it_left_off(repo):
    _, cursor = _all_changes(repo)
    assert repo.get_changes(since=cursor, org_id=ORG, limit=100).changes == []

    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    new = repo.get_changes(since=cursor, org_id=ORG, limit=100).changes
    assert [(c.entity, c.op, c.entity_id) for c in new] == [("requirement", "create", req.id)]


def test_other_org_does_not_see_my_requirements(repo):
    repo.upsert_requirements([_cement_requirement()], org_id=ORG)
    theirs, _ = _all_changes(repo, org=str(uuid4()))
    assert {c.entity for c in theirs} == {"offer"}


def test_reserve_emits_offer_requirement_and_match_updates(repo):
    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    donation = next(
        m
        for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)
        if m.offer_id == CEMENT_DONATION_BANDRA
    )
    _, cursor = _all_changes(repo)
    repo.reserve_match(str(donation.id), Quantity(value=250, unit=Unit.KG), org_id=ORG)
    new = repo.get_changes(since=cursor, org_id=ORG, limit=100).changes
    assert [(c.entity, c.op) for c in new] == [
        ("offer", "update"),
        ("requirement", "update"),
        ("match", "update"),
    ]
    assert new[0].payload["status"] == "reserved"


def test_bad_cursor_is_400(repo):
    for bad in ("abc", "-1"):
        with pytest.raises(HTTPException) as exc:
            repo.get_changes(since=bad, org_id=ORG, limit=10)
        assert exc.value.status_code == 400
