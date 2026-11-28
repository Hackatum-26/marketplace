"""Contract-shape tests. These must stay green — Team A codes against them."""

import pytest
from fastapi.testclient import TestClient

from app.contract_store import category_keys, taxonomy_for_country


def test_health(client: TestClient):
    assert client.get("/v1/health").json()["status"] == "ok"


@pytest.mark.parametrize("country", ["IN", "DE"])
def test_region_config_present(client: TestClient, country: str):
    body = client.get(f"/v1/regions/{country}").json()
    assert body["country_code"] == country
    assert body["match_radius_m"] > 0
    assert body["languages"]


def test_unknown_region_404s(client: TestClient):
    assert client.get("/v1/regions/ZZ").status_code == 404


def test_taxonomy_scoped_to_country(client: TestClient):
    body = client.get("/v1/taxonomy", params={"country": "IN"}).json()
    assert body["categories"]

    in_attrs = {
        a.key for c in taxonomy_for_country("IN").categories for a in c.attributes
    }
    de_attrs = {
        a.key for c in taxonomy_for_country("DE").categories for a in c.attributes
    }
    assert "bis_class" in in_attrs
    assert "bis_class" not in de_attrs
    assert "din_strength_class" in de_attrs


def test_category_keys_are_dotted(_=None):
    assert all("." in key for key in category_keys("IN"))
