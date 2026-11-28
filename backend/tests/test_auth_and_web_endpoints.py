"""Hybrid auth and the web app's endpoints, through the real routes.

Tokens are genuinely signed (ES256 with a throwaway key) and verified by
app.auth; only the JWKS fetch is replaced, so signature, audience, issuer and
expiry checks all run for real.
"""

import time
from types import SimpleNamespace
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from test_repository import (
    CEMENT_DONATION_BANDRA,
    DEALER_BANDRA,
    DEALER_MUNICH,
    NOW,
    ORG,
    _cement_requirement,
    _new_offer,
)

import app.auth
import app.routers.matches
import app.routers.offers
import app.routers.requirements
from app.config import Settings, get_settings
from app.main import app as api
from app.repository import MockRepository

SUPABASE = "https://test-project.supabase.co"
ISSUER = f"{SUPABASE}/auth/v1"
KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())


def token(org_id: str | None, role: str = "dealer", *, key=KEY, **overrides) -> str:
    claims = {
        "sub": str(uuid4()),
        "aud": "authenticated",
        "iss": ISSUER,
        "exp": int(time.time()) + 3600,
        "email": "dealer@example.org",
        "app_metadata": {"role": role, "country_code": "DE", "org_name": "Demo dealer"},
    }
    if org_id:
        claims["app_metadata"]["org_id"] = org_id
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": "test"})


def bearer(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def client(monkeypatch):
    def make(*, mock_mode: bool = True):
        api.dependency_overrides[get_settings] = lambda: Settings(
            mock_mode=mock_mode, supabase_url=SUPABASE
        )
        return TestClient(api)

    signing = SimpleNamespace(key=KEY.public_key())
    monkeypatch.setattr(
        app.auth,
        "_jwk_client",
        lambda url: SimpleNamespace(get_signing_key_from_jwt=lambda t: signing),
    )
    repo = MockRepository(clock=lambda: NOW)
    for router in (app.routers.offers, app.routers.matches, app.routers.requirements):
        monkeypatch.setattr(router, "get_repository", lambda: repo)
    yield make
    api.dependency_overrides.clear()


# -- hybrid auth --------------------------------------------------------------


def test_no_token_is_the_demo_charity_while_mock_mode(client):
    me = client().get("/v1/me").json()
    assert (me["org_id"], me["role"], me["anonymous"]) == (ORG, "charity", True)


def test_no_token_is_rejected_when_mock_mode_is_off(client):
    assert client(mock_mode=False).get("/v1/me").status_code == 401


def test_valid_token_acts_as_its_org(client):
    me = client().get("/v1/me", headers=bearer(token(DEALER_MUNICH))).json()
    assert me["org_id"] == DEALER_MUNICH
    assert (me["role"], me["anonymous"], me["email"]) == ("dealer", False, "dealer@example.org")


@pytest.mark.parametrize(
    "headers",
    [
        bearer(token(DEALER_MUNICH, key=OTHER_KEY)),  # forged signature
        bearer(token(DEALER_MUNICH, exp=int(time.time()) - 60)),  # expired
        bearer(token(DEALER_MUNICH, iss="https://evil.example/auth/v1")),  # other issuer
        bearer(token(DEALER_MUNICH, aud="anon")),  # wrong audience
        bearer(token(None)),  # no org_id in app_metadata
        bearer("not-a-jwt"),
        {"Authorization": f"Basic {token(DEALER_MUNICH)}"},
    ],
    ids=["forged", "expired", "issuer", "audience", "no-org", "garbage", "scheme"],
)
def test_bad_token_never_falls_back_to_the_demo_org(client, headers):
    # Even with anonymous access allowed, a presented-but-invalid token is 401.
    assert client(mock_mode=True).get("/v1/me", headers=headers).status_code == 401


# -- web endpoints ------------------------------------------------------------


def test_dealer_endpoints_require_the_dealer_role(client):
    c = client()
    assert c.get("/v1/offers").status_code == 403  # anonymous = demo charity
    assert c.get("/v1/reservations").status_code == 403
    assert c.get("/v1/offers", headers=bearer(token(DEALER_MUNICH))).status_code == 200


def test_create_offer_over_http(client):
    c = client()
    headers = bearer(token(DEALER_MUNICH))
    offer = _new_offer()
    res = c.post("/v1/offers", json=offer.model_dump(mode="json"), headers=headers)
    assert res.status_code == 201
    assert res.json()["status"] == "active"
    mine = {o["id"] for o in c.get("/v1/offers", headers=headers).json()["offers"]}
    assert str(offer.id) in mine
    assert "0f000000-0000-4000-8000-000000000001" not in mine  # Dadar's, not Munich's

    again = c.post("/v1/offers", json=offer.model_dump(mode="json"), headers=headers)
    assert again.status_code == 409


@pytest.mark.parametrize(
    "change, code",
    [
        ({"item_spec": {"category": "unobtainium"}}, 422),  # not in the taxonomy
        ({"quantity_available": {"value": 3, "unit": "m3"}}, 422),  # cement is sold in kg
        ({"org_id": DEALER_BANDRA}, 403),  # listing on behalf of another dealer
    ],
    ids=["category", "unit", "other-org"],
)
def test_create_offer_validation(client, change, code):
    body = _new_offer().model_dump(mode="json")
    for key, value in change.items():
        body[key] = {**body[key], **value} if isinstance(value, dict) else value
    res = client().post("/v1/offers", json=body, headers=bearer(token(DEALER_MUNICH)))
    assert res.status_code == code


def test_charity_lists_requirements_and_dealer_confirms_over_http(client):
    c = client()
    req = _cement_requirement(kg=250)
    c.post("/v1/requirements:batch", json={"requirements": [req.model_dump(mode="json")]})
    assert [r["id"] for r in c.get("/v1/requirements").json()["requirements"]] == [str(req.id)]

    matches = c.get(f"/v1/requirements/{req.id}/matches").json()["matches"]
    donation = next(m for m in matches if UUID(m["offer_id"]) == CEMENT_DONATION_BANDRA)
    c.post(f"/v1/matches/{donation['id']}/reserve", json={"quantity": {"value": 250, "unit": "kg"}})

    dealer = bearer(token(DEALER_BANDRA))
    [reservation] = c.get("/v1/reservations", headers=dealer).json()["matches"]
    assert reservation["id"] == donation["id"]
    res = c.post(f"/v1/matches/{donation['id']}/confirm", headers=dealer)
    assert (res.status_code, res.json()["status"]) == (200, "confirmed")


def test_client_config_exposes_only_public_values(client):
    body = client().get("/v1/config").json()
    assert set(body) == {"supabase_url", "supabase_publishable_key"}
    assert body["supabase_url"] == SUPABASE


def test_requirement_reservations_over_http(client):
    c = client()  # anonymous = the demo charity
    req = _cement_requirement(kg=500)
    c.post("/v1/requirements:batch", json={"requirements": [req.model_dump(mode="json")]})
    matches = c.get(f"/v1/requirements/{req.id}/matches").json()["matches"]
    donation = next(m for m in matches if m["offer_id"] == str(CEMENT_DONATION_BANDRA))
    c.post(f"/v1/matches/{donation['id']}/reserve", json={"quantity": {"value": 250, "unit": "kg"}})

    [reserved] = c.get(f"/v1/requirements/{req.id}/reservations").json()["matches"]
    assert (reserved["id"], reserved["status"]) == (donation["id"], "reserved")
    assert reserved["offer"]["id"] == str(CEMENT_DONATION_BANDRA)

    # A dealer can't read the charity's reservations, even knowing the id.
    other = c.get(f"/v1/requirements/{req.id}/reservations", headers=bearer(token(DEALER_MUNICH)))
    assert other.status_code == 404
