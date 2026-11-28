"""Matcher v1 — B2 owns this.

Two stages, kept apart on purpose:
  1. hard constraints — an offer either qualifies or it is dropped
  2. score — weighted signals over the survivors, each contributing a
     MatchReason so the UI can explain the ranking without the API
     writing prose

Radius comes from the region config, never a constant here.

Price semantics (assumption, the contract does not say): `Offer.price` is the
price for the whole `quantity_available` lot and `MaterialRequirement.max_price`
is the budget for the whole `quantity_required`. Both are compared per SI unit,
so an offer covering half the need is held to half the budget. `price = None`
is a donation.
"""

import math
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from app.normalise import convert_quantity
from app.schemas import (
    Match,
    MatchReason,
    MatchStatus,
    MaterialRequirement,
    Offer,
    OfferStatus,
    Quantity,
    RegionConfig,
    RequirementStatus,
)

EARTH_RADIUS_M = 6_371_000

WEIGHTS = {
    "distance": 0.40,
    "price": 0.25,
    "expiry": 0.20,
    "batch": 0.15,
}

# Offers expiring within this many days get an expiry boost, scaled linearly.
EXPIRY_HORIZON_DAYS = 30

# Relative tolerance when comparing numeric attributes (dimensions, diameters).
NUMERIC_TOLERANCE = 0.02

# Neutral value for a signal that exists but has no reference point
# (e.g. a priced offer when the requirement sets no budget).
NEUTRAL = 0.5

# Every reason code the matcher can emit, with the params it carries. The apps
# render `match.reason.<code>` from web/src/i18n/en.json; a test keeps the
# three (this table, the emitted reasons, the strings) in sync.
REASON_PARAMS: dict[str, frozenset[str]] = {
    "within_radius": frozenset({"distance_km"}),
    "donation": frozenset(),
    "price_under_budget": frozenset({"percent_below_budget"}),
    "price": frozenset({"amount_minor", "currency"}),
    "expires_soon": frozenset({"days", "date"}),
    "covers_requirement": frozenset({"percent"}),
    "exact_category": frozenset(),
}

_MATCH_NAMESPACE = uuid5(NAMESPACE_URL, "doel:match")

_CLOSED_REQUIREMENT = {RequirementStatus.FULFILLED, RequirementStatus.CANCELLED}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(2 * EARTH_RADIUS_M * math.asin(math.sqrt(a)))


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _utc(dt: datetime | None) -> datetime | None:
    """Contract timestamps are UTC; treat a naive one as UTC rather than crash
    comparing it with an aware one."""
    if dt is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=UTC)


def _now(now: datetime | None) -> datetime:
    return _utc(now) or datetime.now(UTC)


def distance_m(requirement: MaterialRequirement, offer: Offer) -> int | None:
    """Metres between requirement and offer, or None if the requirement has no location."""
    if requirement.location is None:
        return None
    return haversine_m(
        requirement.location.lat,
        requirement.location.lon,
        offer.pickup_location.lat,
        offer.pickup_location.lon,
    )


def _in_unit(quantity: Quantity | None, unit) -> float | None:
    """Value of `quantity` expressed in `unit`; 0 for None; None if incompatible."""
    if quantity is None:
        return 0.0
    try:
        return convert_quantity(quantity, unit).value
    except ValueError:
        return None


def requirement_outstanding(requirement: MaterialRequirement) -> float:
    """How much of the requirement is still needed, in its own unit."""
    unit = requirement.quantity_required.unit
    fulfilled = _in_unit(requirement.quantity_fulfilled, unit) or 0.0
    return max(0.0, requirement.quantity_required.value - fulfilled)


def offer_remaining(offer: Offer, unit) -> float | None:
    """Unreserved offer quantity in `unit`, or None if the units are incompatible."""
    available = _in_unit(offer.quantity_available, unit)
    reserved = _in_unit(offer.quantity_reserved, unit)
    if available is None or reserved is None:
        return None
    return max(0.0, available - reserved)


def _unit_price(money_minor: int, quantity: float) -> float | None:
    return money_minor / quantity if quantity > 0 else None


def attributes_compatible(required: dict, offered: dict) -> bool:
    """Every attribute the requirement states must agree with the offer.

    Numbers agree within NUMERIC_TOLERANCE, strings case-insensitively, other
    values exactly. An attribute the offer does not state is not a conflict:
    surplus listings are often incomplete, so it is left for the human.
    """
    for key, want in required.items():
        if key not in offered or want is None:
            continue
        have = offered[key]
        if isinstance(want, bool) or isinstance(have, bool):
            if want != have:
                return False
        elif isinstance(want, int | float) and isinstance(have, int | float):
            if want == 0:
                if have != 0:
                    return False
            elif abs(have - want) / abs(want) > NUMERIC_TOLERANCE:
                return False
        elif isinstance(want, str) and isinstance(have, str):
            if want.strip().lower() != have.strip().lower():
                return False
        elif want != have:
            return False
    return True


# --------------------------------------------------------------------------
# Stage 1 — hard constraints
# --------------------------------------------------------------------------


def passes_hard_constraints(
    requirement: MaterialRequirement,
    offer: Offer,
    region: RegionConfig,
    *,
    now: datetime | None = None,
) -> bool:
    """True if the offer can serve the requirement at all."""
    now = _now(now)
    unit = requirement.quantity_required.unit

    # What it is
    if offer.item_spec.category != requirement.item_spec.category:
        return False
    if offer.country_code != requirement.country_code:
        return False
    if not attributes_compatible(requirement.item_spec.attributes, offer.item_spec.attributes):
        return False

    # Whether it is still on offer
    if offer.status != OfferStatus.ACTIVE:
        return False
    available_until = _utc(offer.available_until)
    available_from = _utc(offer.available_from)
    needed_by = _utc(requirement.needed_by)
    if available_until is not None and available_until <= now:
        return False
    # Pickup window must open before the material is needed.
    if available_from is not None and needed_by is not None and available_from > needed_by:
        return False

    # How much is left (also rejects offers in an incompatible unit)
    remaining = offer_remaining(offer, unit)
    if remaining is None or remaining <= 0:
        return False

    # Where it is
    d = distance_m(requirement, offer)
    if d is not None and d > region.match_radius_m:
        return False

    # What it costs (donations always pass)
    if requirement.max_price is not None and offer.price is not None:
        if offer.price.currency != requirement.max_price.currency:
            return False
        offer_unit = _unit_price(offer.price.amount_minor, _in_unit(offer.quantity_available, unit))
        budget_unit = _unit_price(
            requirement.max_price.amount_minor, requirement.quantity_required.value
        )
        if offer_unit is None or budget_unit is None or offer_unit > budget_unit:
            return False

    return True


# --------------------------------------------------------------------------
# Stage 2 — score
# --------------------------------------------------------------------------


def _signals(
    requirement: MaterialRequirement,
    offer: Offer,
    region: RegionConfig,
    now: datetime,
) -> dict[str, tuple[float, MatchReason]]:
    """Each available signal as (value in 0..1, reason). Missing data → no entry."""
    unit = requirement.quantity_required.unit
    out: dict[str, tuple[float, MatchReason]] = {}

    # Distance: 1 at the site, 0 at the radius edge.
    d = distance_m(requirement, offer)
    if d is not None:
        value = 1.0 - d / region.match_radius_m if region.match_radius_m > 0 else 1.0
        out["distance"] = (
            _clamp(value),
            MatchReason(code="within_radius", params={"distance_km": round(d / 1000, 1)}),
        )

    # Price: donation = 1, at budget = 0, no budget = neutral.
    if offer.price is None:
        out["price"] = (1.0, MatchReason(code="donation", params={}))
    elif requirement.max_price is not None:
        offer_unit = _unit_price(offer.price.amount_minor, _in_unit(offer.quantity_available, unit))
        budget_unit = _unit_price(
            requirement.max_price.amount_minor, requirement.quantity_required.value
        )
        if offer_unit is not None and budget_unit:
            saving = 1.0 - offer_unit / budget_unit
            out["price"] = (
                _clamp(saving),
                MatchReason(
                    code="price_under_budget",
                    params={"percent_below_budget": round(saving * 100)},
                ),
            )
    else:
        out["price"] = (
            NEUTRAL,
            MatchReason(
                code="price",
                params={
                    "amount_minor": offer.price.amount_minor,
                    "currency": offer.price.currency,
                },
            ),
        )

    # Expiry: expiring now = 1, EXPIRY_HORIZON_DAYS or more away = 0.
    if offer.available_until is not None:
        days = max(0.0, (_utc(offer.available_until) - now).total_seconds() / 86_400)
        out["expiry"] = (
            _clamp(1.0 - days / EXPIRY_HORIZON_DAYS),
            MatchReason(
                code="expires_soon",
                params={
                    "days": math.floor(days),
                    # UTC date; the app formats it for the viewer's locale.
                    "date": _utc(offer.available_until).date().isoformat(),
                },
            ),
        )

    # Batch: share of the outstanding need this one offer covers.
    outstanding = requirement_outstanding(requirement)
    remaining = offer_remaining(offer, unit)
    if outstanding > 0 and remaining is not None:
        coverage = min(1.0, remaining / outstanding)
        out["batch"] = (
            coverage,
            MatchReason(code="covers_requirement", params={"percent": round(coverage * 100)}),
        )

    return out


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def score_offer(
    requirement: MaterialRequirement,
    offer: Offer,
    region: RegionConfig,
    *,
    now: datetime | None = None,
) -> tuple[float, list[MatchReason]]:
    """Weighted score in [0, 1] over the available signals, plus one reason each.

    Signals with no data are left out and the remaining weights renormalised,
    so missing data never drags a score down. Reasons are sorted by weight,
    most important first.
    """
    signals = _signals(requirement, offer, region, _now(now))

    if not signals:
        return NEUTRAL, [MatchReason(code="exact_category", params={}, weight=1.0)]

    total_weight = sum(WEIGHTS[name] for name in signals)
    score = sum(WEIGHTS[name] * value for name, (value, _) in signals.items()) / total_weight

    reasons = []
    for name, (_, reason) in signals.items():
        reasons.append(reason.model_copy(update={"weight": round(WEIGHTS[name] / total_weight, 4)}))
    reasons.sort(key=lambda r: -(r.weight or 0))
    return score, reasons


# --------------------------------------------------------------------------
# Ranking and Match construction
# --------------------------------------------------------------------------


def rank_offers(
    requirement: MaterialRequirement,
    offers: list[Offer],
    region: RegionConfig,
    limit: int = 20,
    *,
    now: datetime | None = None,
) -> list[tuple[Offer, float, list[MatchReason]]]:
    """Filter, score, sort best first (ties broken by offer id), truncate."""
    if region.country_code != requirement.country_code:
        raise ValueError(
            f"region {region.country_code} does not match requirement country "
            f"{requirement.country_code}"
        )
    if requirement.status in _CLOSED_REQUIREMENT or requirement_outstanding(requirement) <= 0:
        return []

    now = _now(now)
    scored = [
        (offer, *score_offer(requirement, offer, region, now=now))
        for offer in offers
        if passes_hard_constraints(requirement, offer, region, now=now)
    ]
    scored.sort(key=lambda row: (-row[1], str(row[0].id)))
    return scored[:limit]


def match_id(requirement_id: UUID, offer_id: UUID) -> UUID:
    """Deterministic: the same requirement/offer pair always yields the same id,
    so replaying Team A's outbox never creates a second match."""
    return uuid5(_MATCH_NAMESPACE, f"{requirement_id}:{offer_id}")


def build_match(
    requirement: MaterialRequirement,
    offer: Offer,
    score: float,
    reasons: list[MatchReason],
    *,
    now: datetime | None = None,
) -> Match:
    unit = requirement.quantity_required.unit
    matched = min(requirement_outstanding(requirement), offer_remaining(offer, unit) or 0.0)
    return Match(
        id=match_id(requirement.id, offer.id),
        requirement_id=requirement.id,
        offer_id=offer.id,
        offer=offer,
        score=round(score, 4),
        distance_m=distance_m(requirement, offer),
        reasons=reasons,
        quantity_matched=Quantity(value=matched, unit=unit),
        status=MatchStatus.PROPOSED,
        expires_at=offer.available_until,
        created_at=_now(now),
    )


def match_requirement(
    requirement: MaterialRequirement,
    offers: list[Offer],
    region: RegionConfig,
    limit: int = 20,
    *,
    now: datetime | None = None,
) -> list[Match]:
    """rank_offers + build_match: what the repository calls."""
    now = _now(now)
    return [
        build_match(requirement, offer, score, reasons, now=now)
        for offer, score, reasons in rank_offers(requirement, offers, region, limit, now=now)
    ]
