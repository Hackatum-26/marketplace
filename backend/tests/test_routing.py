"""Road distances: the OpenRouteService client (against a scripted server) and
the matcher using road routes (with a fake router). No network."""

import json

import httpx
import pytest
from test_matching import BANDRA, COLABA, DADAR, NOW, PUNE, REGION, _offer, _requirement

from app.config import Settings
from app.matching.routing import COOLDOWN_S, OpenRouteService, Route, get_router
from app.matching.scoring import match_requirement

# --------------------------------------------------------------------------
# OpenRouteService client
# --------------------------------------------------------------------------


class Server:
    """Plays the ORS matrix endpoint; answers each request from `reply(body)`."""

    def __init__(self, reply=None, fail=None):
        self.reply = reply or self._by_index
        self.fail = fail
        self.requests: list[dict] = []

    @staticmethod
    def _by_index(body):
        n = len(body["destinations"])
        return {
            "distances": [[1000.0 * (i + 1) for i in range(n)]],
            "durations": [[60.0 * (i + 1) for i in range(n)]],
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append({"url": str(request.url), "headers": request.headers, "body": body})
        if self.fail is not None:
            if isinstance(self.fail, Exception):
                raise self.fail
            return self.fail
        return httpx.Response(200, json=self.reply(body))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _ors(server, clock=None, **kwargs) -> OpenRouteService:
    return OpenRouteService(
        "test-key", transport=httpx.MockTransport(server), clock=clock or Clock(), **kwargs
    )


def test_request_shape():
    server = Server()
    _ors(server).routes(COLABA, [DADAR, BANDRA])
    [req] = server.requests
    assert req["url"] == "https://api.openrouteservice.org/v2/matrix/driving-car"
    assert req["headers"]["authorization"] == "test-key"
    body = req["body"]
    assert body["locations"][0] == [COLABA.lon, COLABA.lat]  # ORS wants [lon, lat]
    assert body["sources"] == [0] and body["destinations"] == [1, 2]
    assert body["metrics"] == ["distance", "duration"]


def test_routes_are_parsed_and_unroutable_pairs_are_none():
    server = Server(reply=lambda b: {"distances": [[1234.5, None]], "durations": [[300.0, None]]})
    assert _ors(server).routes(COLABA, [DADAR, BANDRA]) == [Route(1234, 300), None]


def test_profile_is_configurable():
    server = Server()
    _ors(server, profile="driving-hgv").routes(COLABA, [DADAR])
    assert server.requests[0]["url"].endswith("/v2/matrix/driving-hgv")


def test_results_are_cached():
    server = Server()
    ors = _ors(server)
    first = ors.routes(COLABA, [DADAR, BANDRA])
    assert ors.routes(COLABA, [BANDRA, DADAR]) == [first[1], first[0]]
    assert len(server.requests) == 1


def test_only_uncached_pairs_are_requested():
    server = Server()
    ors = _ors(server)
    ors.routes(COLABA, [DADAR])
    ors.routes(COLABA, [DADAR, BANDRA])
    assert len(server.requests[1]["body"]["destinations"]) == 1


def test_many_destinations_are_chunked():
    server = Server()
    dests = [DADAR.model_copy(update={"lat": DADAR.lat + i * 1e-3}) for i in range(60)]
    routes = _ors(server).routes(COLABA, dests)
    assert len(server.requests) == 2  # 49 + 11
    assert all(r is not None for r in routes)


@pytest.mark.parametrize(
    "fail",
    [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.Response(403, json={"error": "invalid key"}),
        httpx.Response(429, json={"error": "quota"}),
        httpx.Response(200, json={"unexpected": True}),
    ],
)
def test_failure_means_straight_line_and_a_cooldown(fail):
    clock = Clock()
    server = Server(fail=fail)
    ors = _ors(server, clock)
    assert ors.routes(COLABA, [DADAR]) == [None]
    ors.routes(COLABA, [DADAR])  # inside the cooldown: ORS is not asked again
    assert len(server.requests) == 1
    clock.t += COOLDOWN_S + 1
    ors.routes(COLABA, [DADAR])
    assert len(server.requests) == 2


def test_router_only_exists_with_a_key():
    assert get_router(Settings(_env_file=None, ors_api_key="")) is None
    a = get_router(Settings(_env_file=None, ors_api_key="k"))
    b = get_router(Settings(_env_file=None, ors_api_key="k"))
    assert isinstance(a, OpenRouteService) and a is b  # one instance keeps its cache
    assert get_router(Settings(_env_file=None, ors_api_key="other")) is not a


# --------------------------------------------------------------------------
# Matcher with road distances
# --------------------------------------------------------------------------


class FakeRouter:
    name = "fake"

    def __init__(self, routes_by_lat: dict[float, Route | None]):
        self.routes_by_lat = routes_by_lat
        self.calls: list[list] = []

    def routes(self, origin, destinations):
        self.calls.append(destinations)
        return [self.routes_by_lat.get(d.lat) for d in destinations]


def _match(req, offers, router):
    return match_requirement(req, offers, REGION, now=NOW, router=router)


def test_road_distance_replaces_straight_line():
    offer = _offer(DADAR)
    router = FakeRouter({DADAR.lat: Route(21_300, 2_700)})
    [match] = _match(_requirement(), [offer], router)
    assert match.distance_m == 21_300
    reason = next(r for r in match.reasons if r.code == "within_radius")
    assert reason.params == {"distance_km": 21.3, "by_road": True, "drive_min": 45}


def test_offer_inside_the_radius_as_the_crow_flies_but_too_far_by_road_is_dropped():
    offer = _offer(DADAR)  # ~13 km straight line
    router = FakeRouter({DADAR.lat: Route(REGION.match_radius_m + 1, 4_000)})
    assert _match(_requirement(), [offer], router) == []


def test_road_distance_can_change_the_ranking():
    near_by_air, near_by_road = _offer(DADAR), _offer(BANDRA)  # Dadar is closer in a line
    router = FakeRouter({DADAR.lat: Route(40_000, 5_000), BANDRA.lat: Route(20_000, 2_500)})
    ranked = _match(_requirement(), [near_by_air, near_by_road], router)
    assert [m.offer_id for m in ranked] == [near_by_road.id, near_by_air.id]


def test_unroutable_offer_falls_back_to_straight_line():
    offer = _offer(DADAR)
    [match] = _match(_requirement(), [offer], FakeRouter({DADAR.lat: None}))
    reason = next(r for r in match.reasons if r.code == "within_radius")
    assert reason.params["by_road"] is False and reason.params["drive_min"] is None
    assert 10_000 < match.distance_m < 16_000


def test_router_is_asked_once_and_only_for_prefiltered_offers():
    router = FakeRouter({})
    _match(_requirement(), [_offer(DADAR), _offer(BANDRA), _offer(PUNE)], router)
    [call] = router.calls
    assert {d.lat for d in call} == {DADAR.lat, BANDRA.lat}  # Pune is out as the crow flies


def test_no_router_or_no_location_means_straight_line():
    assert _match(_requirement(), [_offer(DADAR)], None)[0].distance_m < 16_000
    router = FakeRouter({})
    _match(_requirement(location=None), [_offer(DADAR)], router)
    assert router.calls == []


def test_default_router_comes_from_settings():
    # conftest clears ORS_API_KEY, so the default is straight line
    [match] = match_requirement(_requirement(), [_offer(DADAR)], REGION, now=NOW)
    reason = next(r for r in match.reasons if r.code == "within_radius")
    assert reason.params["by_road"] is False


# --------------------------------------------------------------------------
# Drawn routes (ORS directions) and GET /v1/route for the web map
# --------------------------------------------------------------------------


def _directions(n_points=3):
    def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        (lon1, lat1), (lon2, lat2) = body["coordinates"]
        coords = [
            [lon1 + (lon2 - lon1) * i / (n_points - 1), lat1 + (lat2 - lat1) * i / (n_points - 1)]
            for i in range(n_points)
        ]
        feature = {
            "geometry": {"coordinates": coords},
            "properties": {"summary": {"distance": 9876.5, "duration": 840.2}},
        }
        return httpx.Response(200, json={"features": [feature]})

    return reply


def test_path_asks_directions_and_flips_to_lat_lon():
    calls = []

    def handler(request):
        calls.append(request)
        return _directions()(request)

    ors = OpenRouteService("k", transport=httpx.MockTransport(handler), clock=Clock())
    path = ors.path(COLABA, DADAR)
    assert str(calls[0].url) == "https://api.openrouteservice.org/v2/directions/driving-car/geojson"
    assert json.loads(calls[0].content)["coordinates"][0] == [COLABA.lon, COLABA.lat]
    assert path.points[0] == (COLABA.lat, COLABA.lon) and path.points[-1] == (DADAR.lat, DADAR.lon)
    assert path.distance_m == 9876 and path.duration_s == 840
    ors.path(COLABA, DADAR)
    assert len(calls) == 1  # cached


def test_long_paths_are_thinned_but_keep_both_ends():
    from app.matching.routing import MAX_PATH_POINTS

    ors = OpenRouteService("k", transport=httpx.MockTransport(_directions(5001)), clock=Clock())
    path = ors.path(COLABA, DADAR)
    assert len(path.points) <= MAX_PATH_POINTS + 1
    assert path.points[0] == pytest.approx((COLABA.lat, COLABA.lon))
    assert path.points[-1] == pytest.approx((DADAR.lat, DADAR.lon))


def test_path_failure_cools_down_and_no_route_is_none():
    clock = Clock()
    hits = []

    def down(request):
        hits.append(1)
        return httpx.Response(503)

    ors = OpenRouteService("k", transport=httpx.MockTransport(down), clock=clock)
    assert ors.path(COLABA, DADAR) is None
    assert ors.path(COLABA, BANDRA) is None
    assert len(hits) == 1  # second call skipped during the cooldown
    clock.t += COOLDOWN_S + 1
    unroutable = OpenRouteService(
        "k", transport=httpx.MockTransport(lambda r: httpx.Response(404)), clock=clock
    )
    assert unroutable.path(COLABA, DADAR) is None


def _route(client, a, b):
    params = {"from_lat": a.lat, "from_lon": a.lon, "to_lat": b.lat, "to_lon": b.lon}
    return client.get("/v1/route", params=params)


def test_route_endpoint_is_straight_without_a_key():
    from fastapi.testclient import TestClient

    from app.main import app

    res = _route(TestClient(app), COLABA, DADAR)
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "straight"
    assert body["path"] == [[COLABA.lat, COLABA.lon], [DADAR.lat, DADAR.lon]]
    assert 10_000 < body["distance_m"] < 15_000


def test_route_endpoint_draws_the_road_with_ors(monkeypatch):
    from fastapi.testclient import TestClient

    import app.routers.route as route_router
    from app.main import app

    ors = OpenRouteService("k", transport=httpx.MockTransport(_directions(4)), clock=Clock())
    monkeypatch.setattr(route_router, "get_router", lambda: ors)
    body = _route(TestClient(app), COLABA, DADAR).json()
    assert body["source"] == "road" and len(body["path"]) == 4
    assert body["distance_m"] == 9876 and body["duration_s"] == 840
    # far beyond any region radius: straight, ORS not asked
    far = _route(TestClient(app), COLABA, PUNE.model_copy(update={"lat": 28.6})).json()
    assert far["source"] == "straight"


def test_route_endpoint_rejects_bad_coordinates():
    from fastapi.testclient import TestClient

    from app.main import app

    res = TestClient(app).get(
        "/v1/route", params={"from_lat": 91, "from_lon": 0, "to_lat": 0, "to_lon": 0}
    )
    assert res.status_code == 422
