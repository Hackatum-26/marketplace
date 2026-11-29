import os

# Tests never call OpenRouteService: matching uses straight-line distance
# unless a test passes its own router. Set before settings are first read, so
# a real ORS_API_KEY in a developer's .env cannot leak into the test run.
os.environ["ORS_API_KEY"] = ""
# Same for live fuel prices: tests cost fuel at the static config price.
os.environ["COLLECTAPI_KEY"] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
