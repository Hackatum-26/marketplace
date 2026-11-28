"""Matcher v1 — B2 owns this.

Two stages, kept apart on purpose:
  1. hard constraints — an offer either qualifies or it is dropped
  2. score — weighted signals over the survivors, each contributing a
     MatchReason so the UI can explain the ranking without the API
     writing prose

Radius comes from the region config, never a constant here.
"""

import math

from app.schemas import (
    MatchReason,
    MaterialRequirement,
    Offer,
    RegionConfig,
)

EARTH_RADIUS_M = 6_371_000

WEIGHTS = {
    "distance": 0.40,
    "price": 0.25,
    "expiry": 0.20,
    "batch": 0.15,
}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(2 * EARTH_RADIUS_M * math.asin(math.sqrt(a)))


def passes_hard_constraints(
    requirement: MaterialRequirement,
    offer: Offer,
    region: RegionConfig,
) -> bool:
    raise NotImplementedError("B2: category, country, unit, radius, expiry, budget")


def score_offer(
    requirement: MaterialRequirement,
    offer: Offer,
    region: RegionConfig,
) -> tuple[float, list[MatchReason]]:
    raise NotImplementedError("B2: weighted score + one MatchReason per signal")


def rank_offers(
    requirement: MaterialRequirement,
    offers: list[Offer],
    region: RegionConfig,
    limit: int = 20,
) -> list[tuple[Offer, float, list[MatchReason]]]:
    raise NotImplementedError("B2: filter, score, sort desc, truncate to limit")
