"""Road distances for the matcher — B2 (decision D11).

The matcher filters and scores by distance. Straight-line (haversine) distance
is the fallback; with an OpenRouteService key it uses real road distance and
drive time from the ORS matrix API:

    POST https://api.openrouteservice.org/v2/matrix/{profile}

One request covers a requirement site and all its candidate offers, so a
match listing costs one call, not one per offer.

Robustness:
  - No key → no router → straight line. Tests and CI always run this way.
  - A pair ORS cannot route (null in the matrix) falls back to straight line.
  - Any error or timeout → straight line for that request, and ORS is skipped
    for COOLDOWN_S so a dead service does not slow every listing.
  - Results are cached per (site, pickup) pair; offers do not move, so repeat
    listings hit the cache and stay inside the free tier's daily quota.
"""

import logging
import threading
import time
from collections import OrderedDict
from typing import NamedTuple, Protocol

import httpx

from app.config import Settings, get_settings
from app.schemas import GeoPoint

log = logging.getLogger(__name__)

ORS_BASE_URL = "https://api.openrouteservice.org"

# Locations per matrix request (1 origin + this many destinations); well under
# the public API's per-request limit.
MAX_DESTINATIONS = 49

COOLDOWN_S = 60.0
CACHE_SIZE = 10_000


class Route(NamedTuple):
    distance_m: int
    duration_s: int | None


class DistanceProvider(Protocol):
    name: str

    def routes(self, origin: GeoPoint, destinations: list[GeoPoint]) -> list[Route | None]:
        """One entry per destination; None = unknown, use straight line."""
        ...


def _key(origin: GeoPoint, dest: GeoPoint) -> tuple[float, float, float, float]:
    # ~1 m precision; enough to share a cache entry between identical points.
    return (round(origin.lat, 5), round(origin.lon, 5), round(dest.lat, 5), round(dest.lon, 5))


class OpenRouteService:
    """DistanceProvider backed by the OpenRouteService matrix API."""

    name = "openrouteservice"

    def __init__(
        self,
        api_key: str,
        *,
        profile: str = "driving-car",
        base_url: str = ORS_BASE_URL,
        timeout_s: float = 5.0,
        transport: httpx.BaseTransport | None = None,
        clock=time.monotonic,
    ) -> None:
        self.api_key = api_key
        self.profile = profile
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self._transport = transport
        self._clock = clock
        self._cache: OrderedDict[tuple, Route | None] = OrderedDict()
        self._lock = threading.Lock()
        self._down_until = 0.0

    def routes(self, origin: GeoPoint, destinations: list[GeoPoint]) -> list[Route | None]:
        keys = [_key(origin, d) for d in destinations]
        with self._lock:
            missing = [i for i, k in enumerate(keys) if k not in self._cache]
            skip = self._clock() < self._down_until
        if missing and not skip:
            try:
                fetched = self._fetch(origin, [destinations[i] for i in missing])
            except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                log.warning("openrouteservice failed (%s); straight-line for %ss", exc, COOLDOWN_S)
                with self._lock:
                    self._down_until = self._clock() + COOLDOWN_S
            else:
                with self._lock:
                    for i, route in zip(missing, fetched, strict=True):
                        self._cache[keys[i]] = route
                    while len(self._cache) > CACHE_SIZE:
                        self._cache.popitem(last=False)
        with self._lock:
            return [self._cache.get(k) for k in keys]

    def _fetch(self, origin: GeoPoint, destinations: list[GeoPoint]) -> list[Route | None]:
        out: list[Route | None] = []
        url = f"{self.base_url}/v2/matrix/{self.profile}"
        headers = {"Authorization": self.api_key}
        with httpx.Client(timeout=self.timeout_s, transport=self._transport) as client:
            for start in range(0, len(destinations), MAX_DESTINATIONS):
                chunk = destinations[start : start + MAX_DESTINATIONS]
                body = {
                    # ORS takes [lon, lat], not [lat, lon].
                    "locations": [[origin.lon, origin.lat]] + [[d.lon, d.lat] for d in chunk],
                    "sources": [0],
                    "destinations": list(range(1, len(chunk) + 1)),
                    "metrics": ["distance", "duration"],
                    "units": "m",
                }
                response = client.post(url, json=body, headers=headers)
                response.raise_for_status()
                data = response.json()
                distances = data["distances"][0]
                durations = (data.get("durations") or [[None] * len(chunk)])[0]
                if len(distances) != len(chunk):
                    raise ValueError("matrix size does not match the request")
                for dist, dur in zip(distances, durations, strict=True):
                    if dist is None:  # ORS found no route for this pair
                        out.append(None)
                    else:
                        out.append(Route(int(dist), None if dur is None else int(dur)))
        return out


_router: OpenRouteService | None = None
_router_config: tuple | None = None


def get_router(settings: Settings | None = None) -> DistanceProvider | None:
    """The road-distance provider, or None for straight line (no ORS_API_KEY).

    Kept as one instance per configuration so its cache survives across
    requests in a long-lived process.
    """
    global _router, _router_config
    settings = settings or get_settings()
    if not settings.ors_api_key:
        return None
    config = (settings.ors_api_key, settings.ors_profile, settings.ors_timeout_s)
    if _router is None or _router_config != config:
        _router = OpenRouteService(
            settings.ors_api_key, profile=settings.ors_profile, timeout_s=settings.ors_timeout_s
        )
        _router_config = config
    return _router
