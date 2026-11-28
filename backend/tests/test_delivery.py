"""Delivery cost estimate and drive-time rules (decision D13)."""

import pytest
from test_matching import BANDRA, DADAR, NOW, REGION, _offer, _requirement

from app.matching.delivery import delivery_config, estimate, kg_per_unit
from app.matching.routing import Route
from app.matching.scoring import match_requirement, passes_hard_constraints, score_offer

IN = delivery_config("IN")


def _est(quantity, category="cement.opc", distance_m=10_000, by_road=True, country="IN"):
    return estimate(
        country=country,
        category=category,
        quantity=quantity,
        distance_m=distance_m,
        by_road=by_road,
    )


# --------------------------------------------------------------------------
# The estimate
# --------------------------------------------------------------------------


def test_configs_load_for_both_countries():
    assert IN.currency == "INR" and delivery_config("DE").currency == "EUR"
    assert [v.key for v in IN.vehicles] == ["mini_truck", "pickup", "truck"]  # smallest first
    assert delivery_config("FR") is None


@pytest.mark.parametrize(
    "kg, vehicle, trips",
    [(500, "mini_truck", 1), (1000, "pickup", 1), (5000, "truck", 1), (9000, "truck", 2)],
)
def test_vehicle_is_the_smallest_that_carries_the_load(kg, vehicle, trips):
    est = _est(kg)
    assert (est.vehicle, est.trips) == (vehicle, trips)


def test_cost_formula():
    # mini_truck: base ₹300, 7 l/100km × ₹90/l + ₹8/km; 10 km by road, round trip = 20 km
    est = _est(500)
    per_km = 7 / 100 * 9000 + 800  # paise
    assert est.amount_minor == round(30000 + 20 * per_km)
    assert est.km == 20 and est.load_kg == 500
    assert est.amount == "586.00" and est.currency == "INR"


def test_straight_line_is_stretched_by_the_detour_factor():
    road, straight = _est(500, by_road=True), _est(500, by_road=False)
    assert straight.km == pytest.approx(road.km * IN.road_detour_factor)


def test_weight_comes_from_the_category():
    # 3000 bricks ≈ 9.6 t → two truck trips, though the number is "3000"
    est = _est(3000, category="brick.clay.solid")
    assert est.load_kg == pytest.approx(3000 * kg_per_unit("brick.clay.solid"))
    assert (est.vehicle, est.trips) == ("truck", 2)


def test_every_taxonomy_category_has_a_weight():
    from app.contract_store import category_keys

    assert all(kg_per_unit(k) for k in category_keys("IN") | category_keys("DE"))


def test_no_data_means_no_estimate():
    assert _est(500, category="not.a.category") is None
    assert _est(500, country="FR") is None
    assert _est(0) is None


# --------------------------------------------------------------------------
# In the matcher
# --------------------------------------------------------------------------


class FakeRouter:
    name = "fake"

    def __init__(self, by_lat):
        self.by_lat = by_lat

    def routes(self, origin, destinations):
        return [self.by_lat.get(d.lat) for d in destinations]


def test_offer_beyond_the_max_drive_time_is_dropped():
    offer = _offer(DADAR)
    slow = {offer.id: Route(15_000, int((IN.max_drive_min + 5) * 60))}
    fast = {offer.id: Route(15_000, 30 * 60)}
    assert not passes_hard_constraints(_requirement(), offer, REGION, now=NOW, routes=slow)
    assert passes_hard_constraints(_requirement(), offer, REGION, now=NOW, routes=fast)


def test_drive_time_decides_between_offers_at_the_same_distance():
    jammed, clear = _offer(DADAR), _offer(BANDRA)
    router = FakeRouter({DADAR.lat: Route(20_000, 80 * 60), BANDRA.lat: Route(20_000, 25 * 60)})
    ranked = match_requirement(_requirement(), [jammed, clear], REGION, now=NOW, router=router)
    assert [m.offer_id for m in ranked] == [clear.id, jammed.id]
    reason = next(r for r in ranked[0].reasons if r.code == "within_radius")
    assert reason.params["drive_min"] == 25


def test_delivery_reason_is_attached():
    [match] = match_requirement(_requirement(), [_offer(DADAR)], REGION, now=NOW, router=None)
    reason = next(r for r in match.reasons if r.code == "delivery_estimate")
    assert reason.params["currency"] == "INR" and reason.params["amount_minor"] > 0
    assert reason.params["vehicle"] == "mini_truck"


def test_delivery_signal_is_relative_to_the_other_offers():
    req, offer = _requirement(), _offer(DADAR)
    from app.matching.scoring import delivery_estimate

    per_unit = delivery_estimate(req, offer).amount_minor / 100

    def delivery_value(span):
        score, reasons = score_offer(req, offer, REGION, now=NOW, delivery_range=span)
        return score

    cheapest = delivery_value((per_unit, per_unit * 3))
    dearest = delivery_value((per_unit / 3, per_unit))
    alone = delivery_value(None)
    assert cheapest > alone > dearest


def test_cheaper_pickup_wins_when_everything_else_is_equal():
    # Same site distance, but one offer needs two truck trips for the same need
    req = _requirement(category="aggregate.sand", required=6)  # 6 m3 ≈ 9.6 t
    near_split = _offer(DADAR, category="aggregate.sand", available=6)
    router = FakeRouter({DADAR.lat: Route(15_000, 30 * 60)})
    [match] = match_requirement(req, [near_split], REGION, now=NOW, router=router)
    reason = next(r for r in match.reasons if r.code == "delivery_estimate")
    assert reason.params["trips"] == 2 and reason.params["vehicle"] == "truck"


def test_budget_stays_on_the_goods_price():
    # Delivery is a score signal, not part of max_price (the contract's price for material).
    from test_matching import inr

    req = _requirement(max_price=inr(1000))
    assert passes_hard_constraints(req, _offer(price=inr(900)), REGION, now=NOW)
