"""POST /v1/intake:parse through the real route, on the dummy provider."""

import test_auth_and_web_endpoints as web
from test_auth_and_web_endpoints import DEALER_MUNICH, bearer, token

from app.schemas import ItemSpec

client = web.client  # the hybrid-auth fixture: real ES256 tokens, mock repository


def test_listing_text_becomes_an_item_spec_draft(client):
    res = client().post(
        "/v1/intake:parse",
        json={
            "text": "20 bags OPC cement grade 53, surplus",
            "country_code": "IN",
            "photo_urls": ["https://example.org/a.jpg"],
        },
        headers=bearer(token(DEALER_MUNICH)),
    )
    assert res.status_code == 200
    body = res.json()
    spec = ItemSpec.model_validate(body["item_spec"])
    assert spec.category == "cement.opc"
    assert spec.quantity.unit == "kg"
    assert spec.source == "text_parse"
    assert spec.photo_urls == ["https://example.org/a.jpg"]
    # The dummy never claims to be sure, so a human always checks its draft.
    assert body["needs_review"] is True
    assert body["confidence"] == spec.confidence
    assert body["suggested_categories"][0]["category"] == "cement.opc"
    for p in body["problems"]:
        assert set(p) == {"code", "detail"}


def test_text_no_category_fits_returns_no_draft(client):
    res = client().post(
        "/v1/intake:parse",
        json={"text": "zzzz qqqq", "country_code": "IN"},
        headers=bearer(token(DEALER_MUNICH)),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["item_spec"] is None
    assert body["needs_review"] is True
    assert [p["code"] for p in body["problems"]] == ["unknown_category"]


def test_demo_charity_may_parse_too(client):
    # No token = the demo charity; charities describe requirements in text too.
    res = client().post("/v1/intake:parse", json={"text": "500 kg cement", "country_code": "IN"})
    assert res.status_code == 200


def test_unknown_country_is_404(client):
    res = client().post("/v1/intake:parse", json={"text": "cement", "country_code": "ZZ"})
    assert res.status_code == 404


def test_empty_text_is_rejected(client):
    res = client().post("/v1/intake:parse", json={"text": "", "country_code": "IN"})
    assert res.status_code == 422


def test_signed_out_is_401_when_mock_mode_is_off(client):
    res = client(mock_mode=False).post(
        "/v1/intake:parse", json={"text": "cement", "country_code": "IN"}
    )
    assert res.status_code == 401
