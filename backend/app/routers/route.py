"""A route to draw on the web map — a web addition, not in the Team A contract.

The matcher only needs distances (ORS matrix). The map wants the road itself,
so this asks the ORS directions API for one pair at a time, as the map opens.
Without ORS_API_KEY, or when ORS can't route the pair or is failing, the
answer is a straight line, flagged `source: "straight"` so the map can draw it
dashed. Callers already know both points (their own site and a public offer),
so nothing private passes through here.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.auth import CurrentPrincipal
from app.matching.routing import get_router
from app.matching.scoring import haversine_m
from app.schemas import GeoPoint

router = APIRouter()

# Beyond this the pair is outside any region's radius, so no match uses it;
# don't spend ORS quota on it.
MAX_ROUTED_M = 300_000

Lat = Annotated[float, Query(ge=-90, le=90)]
Lon = Annotated[float, Query(ge=-180, le=180)]


class RouteResponse(BaseModel):
    source: Literal["road", "straight"]
    # [lat, lon] pairs from the first point to the second.
    path: list[tuple[float, float]]
    distance_m: int
    duration_s: int | None = None


@router.get("/route", response_model=RouteResponse)
def get_route(
    _: CurrentPrincipal, from_lat: Lat, from_lon: Lon, to_lat: Lat, to_lon: Lon
) -> RouteResponse:
    a, b = GeoPoint(lat=from_lat, lon=from_lon), GeoPoint(lat=to_lat, lon=to_lon)
    straight = haversine_m(a.lat, a.lon, b.lat, b.lon)
    ors = get_router()
    found = None
    if straight <= MAX_ROUTED_M and ors is not None and hasattr(ors, "path"):
        found = ors.path(a, b)
    if found is None:
        return RouteResponse(
            source="straight", path=[(a.lat, a.lon), (b.lat, b.lon)], distance_m=straight
        )
    return RouteResponse(
        source="road",
        path=found.points,
        distance_m=found.distance_m,
        duration_s=found.duration_s,
    )
