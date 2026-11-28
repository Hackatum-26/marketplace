"""Matcher fixtures. Unit tests on fixtures are mandatory."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.matching.scoring import (
    attributes_compatible,
    build_match,
    haversine_m,
    match_id,
    match_requirement,
    passes_hard_constraints,
    rank_offers,
    score_offer,
)
from app.schemas import (
    GeoPoint,
    ItemSpec,
    MaterialRequirement,
    Money,
    Offer,
    OfferStatus,
    Quantity,
    RegionConfig,
    RequirementStatus,
    Unit,
)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

REGION = RegionConfig(
    country_code="IN",
    currency="INR",
    units="metric",
    languages=["en"],
    default_locale="en-IN",
    timezone="Asia/Kolkata",
    standards_provider="BIS",
    match_radius_m=50_000,
    taxonomy_version="1.0.0",
)

# Colaba is the requirement site; Dadar ~13 km, Bandra ~17 km, Pune ~120 km.
COLABA = GeoPoint(lat=18.9067, lon=72.8147)
DADAR = GeoPoint(lat=19.0176, lon=72.8562)
BANDRA = GeoPoint(lat=19.0596, lon=72.8295)
PUNE = GeoPoint(lat=18.5204, lon=73.8567)


def _spec(category: str = "cement.opc", attributes: dict | None = None) -> ItemSpec:
    return ItemSpec(
        id=uuid4(),
        taxonomy_version="1.0.0",
        category=category,
        attributes=attributes or {},
        quantity=Quantity(value=100, unit=Unit.KG),
        country_code="IN",
    )


def _requirement(
    location: GeoPoint | None = COLABA,
    category: str = "cement.opc",
    *,
    attributes: dict | None = None,
    required: float = 100,
    fulfilled: float | None = None,
    max_price: Money | None = None,
    needed_by: datetime | None = None,
    status: RequirementStatus = RequirementStatus.OPEN,
) -> MaterialRequirement:
    return MaterialRequirement(
        id=uuid4(),
        org_id=uuid4(),
        country_code="IN",
        item_spec=_spec(category, attributes),
        quantity_required=Quantity(value=required, unit=Unit.KG),
        quantity_fulfilled=Quantity(value=fulfilled, unit=Unit.KG)
        if fulfilled is not None
        else None,
        location=location,
        max_price=max_price,
        needed_by=needed_by,
        status=status,
    )


def _offer(
    location: GeoPoint = BANDRA,
    category: str = "cement.opc",
    offer_id: UUID | None = None,
    *,
    attributes: dict | None = None,
    available: float = 100,
    unit: Unit = Unit.KG,
    reserved: float | None = None,
    price: Money | None = None,
    available_from: datetime | None = None,
    available_until: datetime | None = None,
    status: OfferStatus = OfferStatus.ACTIVE,
) -> Offer:
    return Offer(
        id=offer_id or uuid4(),
        org_id=uuid4(),
        country_code="IN",
        item_spec=_spec(category, attributes),
        quantity_available=Quantity(value=available, unit=unit),
        quantity_reserved=Quantity(value=reserved, unit=unit) if reserved is not None else None,
        price=price,
        pickup_location=location,
        available_from=available_from,
        available_until=available_until,
        status=status,
    )


def inr(rupees: int) -> Money:
    return Money(amount_minor=rupees * 100, currency="INR")


def passes(req, offer) -> bool:
    return passes_hard_constraints(req, offer, REGION, now=NOW)


def ranked_ids(req, offers) -> list[UUID]:
    return [o.id for o, _, _ in rank_offers(req, offers, REGION, now=NOW)]


# --------------------------------------------------------------------------
# Distance
# --------------------------------------------------------------------------


def test_haversine_mumbai_distance():
    # Colaba -> Bandra, roughly 17 km
    d = haversine_m(18.9067, 72.8147, 19.0596, 72.8295)
    assert 15_000 < d < 20_000


def test_haversine_zero():
    assert haversine_m(19.0, 72.8, 19.0, 72.8) == 0


# --------------------------------------------------------------------------
# Hard constraints
# --------------------------------------------------------------------------


def test_rejects_offer_outside_radius():
    assert passes(_requirement(), _offer(BANDRA))
    assert not passes(_requirement(), _offer(PUNE))


def test_requirement_without_location_skips_radius():
    assert passes(_requirement(location=None), _offer(PUNE))


def test_rejects_offer_with_different_category():
    assert not passes(_requirement(), _offer(category="steel.rebar"))


@pytest.mark.parametrize(
    "status", [OfferStatus.DRAFT, OfferStatus.RESERVED, OfferStatus.CLOSED, OfferStatus.EXPIRED]
)
def test_rejects_offer_that_is_not_active(status):
    assert not passes(_requirement(), _offer(status=status))


def test_rejects_expired_offer():
    assert not passes(_requirement(), _offer(available_until=NOW - timedelta(hours=1)))
    assert passes(_requirement(), _offer(available_until=NOW + timedelta(hours=1)))


def test_rejects_offer_available_only_after_needed_by():
    req = _requirement(needed_by=NOW + timedelta(days=3))
    assert not passes(req, _offer(available_from=NOW + timedelta(days=5)))
    assert passes(req, _offer(available_from=NOW + timedelta(days=1)))


def test_rejects_fully_reserved_offer():
    assert not passes(_requirement(), _offer(available=100, reserved=100))
    assert passes(_requirement(), _offer(available=100, reserved=60))


def test_rejects_offer_in_incompatible_unit():
    assert not passes(_requirement(), _offer(unit=Unit.M2))


def test_budget_is_compared_per_unit():
    # Budget ₹1000 for 100 kg = ₹10/kg.
    req = _requirement(max_price=inr(1000))
    assert passes(req, _offer(available=50, price=inr(450)))  # ₹9/kg
    assert not passes(req, _offer(available=50, price=inr(600)))  # ₹12/kg


def test_donation_always_passes_budget():
    assert passes(_requirement(max_price=inr(1)), _offer(price=None))


def test_rejects_budget_in_other_currency():
    req = _requirement(max_price=inr(1000))
    assert not passes(req, _offer(price=Money(amount_minor=100, currency="EUR")))


def test_attributes_must_agree():
    req = _requirement(category="steel.rebar", attributes={"diameter_mm": 12})
    assert passes(req, _offer(category="steel.rebar", attributes={"diameter_mm": 12}))
    assert not passes(req, _offer(category="steel.rebar", attributes={"diameter_mm": 8}))


def test_attribute_rules():
    assert attributes_compatible({"diameter_mm": 12}, {"diameter_mm": 12.1})  # within 2%
    assert not attributes_compatible({"diameter_mm": 12}, {"diameter_mm": 12.5})
    assert attributes_compatible({"grade": "Fe500"}, {"grade": "fe500 "})  # case/space
    assert attributes_compatible({"grade": "Fe500"}, {})  # offer silent = no conflict
    assert not attributes_compatible({"washed": True}, {"washed": False})


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------


def test_closer_offer_scores_higher():
    near, far = _offer(DADAR), _offer(BANDRA)
    assert ranked_ids(_requirement(), [far, near]) == [near.id, far.id]


def test_cheaper_offer_scores_higher():
    req = _requirement(max_price=inr(1000))
    cheap = _offer(price=inr(300))
    dear = _offer(price=inr(900))
    assert ranked_ids(req, [dear, cheap]) == [cheap.id, dear.id]


def test_donation_beats_priced_offer():
    req = _requirement(max_price=inr(1000))
    gift, priced = _offer(price=None), _offer(price=inr(500))
    assert ranked_ids(req, [priced, gift]) == [gift.id, priced.id]


def test_sooner_expiring_offer_scores_higher():
    soon = _offer(available_until=NOW + timedelta(days=2))
    later = _offer(available_until=NOW + timedelta(days=25))
    assert ranked_ids(_requirement(), [later, soon]) == [soon.id, later.id]


def test_bigger_batch_scores_higher():
    full, half = _offer(available=100), _offer(available=50)
    assert ranked_ids(_requirement(required=100), [half, full]) == [full.id, half.id]


def test_score_is_within_unit_interval():
    for offer in (
        _offer(),
        _offer(PUNE),
        _offer(price=inr(10), available_until=NOW + timedelta(days=1)),
    ):
        score, _ = score_offer(
            _requirement(location=None, max_price=inr(1000)), offer, REGION, now=NOW
        )
        assert 0.0 <= score <= 1.0


def test_every_score_has_at_least_one_reason():
    for req in (_requirement(), _requirement(location=None)):
        _, reasons = score_offer(req, _offer(), REGION, now=NOW)
        assert reasons
    ranked = rank_offers(_requirement(), [_offer(BANDRA), _offer(DADAR)], REGION, now=NOW)
    assert all(reasons for _, _, reasons in ranked)


def test_reasons_are_codes_sorted_by_weight_and_sum_to_one():
    req = _requirement(max_price=inr(1000))
    offer = _offer(price=inr(500), available_until=NOW + timedelta(days=5))
    _, reasons = score_offer(req, offer, REGION, now=NOW)
    codes = [r.code for r in reasons]
    assert codes == [
        "within_radius",
        "price_under_budget",
        "expires_soon",
        "delivery_estimate",
        "covers_requirement",
    ]
    assert sum(r.weight for r in reasons) == pytest.approx(1.0, abs=1e-3)
    assert all(" " not in r.code for r in reasons)  # i18n keys, not sentences


def test_missing_signals_do_not_lower_the_score():
    # No location, no budget, no expiry: only donation + batch remain, both perfect.
    score, _ = score_offer(_requirement(location=None), _offer(price=None), REGION, now=NOW)
    assert score == pytest.approx(1.0)


# --------------------------------------------------------------------------
# Ranking
# --------------------------------------------------------------------------


def test_rank_drops_ineligible_and_respects_limit():
    offers = [_offer(BANDRA), _offer(PUNE), _offer(DADAR), _offer(category="steel.rebar")]
    assert len(rank_offers(_requirement(), offers, REGION, now=NOW)) == 2
    assert len(rank_offers(_requirement(), offers, REGION, limit=1, now=NOW)) == 1


def test_ranking_is_deterministic_on_ties():
    a = _offer(offer_id=UUID(int=1))
    b = _offer(offer_id=UUID(int=2))
    assert ranked_ids(_requirement(), [b, a]) == [a.id, b.id]


def test_rank_rejects_wrong_region():
    de = REGION.model_copy(update={"country_code": "DE"})
    with pytest.raises(ValueError):
        rank_offers(_requirement(), [_offer()], de, now=NOW)


@pytest.mark.parametrize("status", [RequirementStatus.FULFILLED, RequirementStatus.CANCELLED])
def test_closed_requirement_gets_no_matches(status):
    assert rank_offers(_requirement(status=status), [_offer()], REGION, now=NOW) == []


def test_fully_fulfilled_requirement_gets_no_matches():
    assert rank_offers(_requirement(required=100, fulfilled=100), [_offer()], REGION, now=NOW) == []


def test_naive_datetimes_do_not_crash():
    naive = datetime(2026, 12, 30, 12, 0)
    assert passes(_requirement(needed_by=naive), _offer(available_until=naive))


# --------------------------------------------------------------------------
# Match construction
# --------------------------------------------------------------------------


def test_match_id_is_deterministic():
    r, o = uuid4(), uuid4()
    assert match_id(r, o) == match_id(r, o)
    assert match_id(r, o) != match_id(o, r)


def test_quantity_matched_is_what_is_still_needed_and_available():
    req = _requirement(required=100, fulfilled=30)  # 70 outstanding
    big = build_match(req, _offer(available=500), 0.9, [], now=NOW)
    small = build_match(req, _offer(available=100, reserved=80), 0.9, [], now=NOW)
    assert big.quantity_matched.value == pytest.approx(70)
    assert small.quantity_matched.value == pytest.approx(20)


def test_match_requirement_builds_contract_matches():
    req = _requirement()
    offer = _offer(DADAR)
    [match] = match_requirement(req, [offer, _offer(PUNE)], REGION, now=NOW)
    assert match.id == match_id(req.id, offer.id)
    assert match.requirement_id == req.id and match.offer_id == offer.id
    assert match.status == "proposed"
    assert 10_000 < match.distance_m < 16_000
    assert match.reasons


# --------------------------------------------------------------------------
# Reason codes ↔ English strings
# --------------------------------------------------------------------------


def _all_reason_scenarios():
    budget = _requirement(max_price=inr(1000))
    yield budget, _offer(price=inr(500), available_until=NOW + timedelta(days=3))
    yield budget, _offer(price=None)
    yield _requirement(), _offer(price=inr(500))  # priced, no budget
    yield _requirement(location=None), _offer(price=None)


def test_every_emitted_reason_is_registered_with_its_params():
    from app.matching.scoring import REASON_PARAMS

    seen = set()
    for req, offer in _all_reason_scenarios():
        _, reasons = score_offer(req, offer, REGION, now=NOW)
        for r in reasons:
            assert r.code in REASON_PARAMS, r.code
            assert set(r.params) == REASON_PARAMS[r.code], r.code
            seen.add(r.code)
    # the no-signal fallback can only be reached with no batch signal
    seen.add("exact_category")
    seen.add("planned_share")  # emitted by matcher v2 plans, tested in test_allocation.py
    assert seen == set(REASON_PARAMS)


def test_every_reason_code_has_an_english_string():
    import json
    import re

    from app.config import CONTRACT_DIR
    from app.matching.scoring import REASON_PARAMS

    # The web app's English file is the one place reason strings live.
    en = CONTRACT_DIR.parent / "web" / "src" / "i18n" / "en.json"
    strings = json.loads(en.read_text(encoding="utf-8"))
    for code, params in REASON_PARAMS.items():
        text = strings[f"match.reason.{code}"]
        placeholders = set(re.findall(r"{(\w+)}", text))
        assert placeholders <= params, (code, placeholders - params)
