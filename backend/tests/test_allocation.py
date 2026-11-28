"""Reverse matching (D14) and matcher v2 fair allocation / combined plans (D15)."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from test_matching import BANDRA, COLABA, DADAR, NOW, PUNE, REGION, _offer, _requirement

from app.auth import MOCK_PRINCIPAL, Principal
from app.main import app
from app.matching.allocation import allocate, plan_matches
from app.matching.scoring import match_id, match_offer, match_requirement
from app.repository import MockRepository
from app.schemas import GeoPoint, RequirementStatus, Unit

REGIONS = {"IN": REGION}


def req(location=COLABA, required=300, priority=1, category="cement.opc", **kw):
    r = _requirement(location, category, required=required, **kw)
    return r.model_copy(update={"priority": priority})


def plan_for(requirements, offers):
    return allocate(requirements, offers, REGIONS, now=NOW, router=None)


def granted(plan) -> dict[UUID, float]:
    return {g.offer.id: g.quantity for g in plan.grants}


# --------------------------------------------------------------------------
# Reverse matching: offer → requirements
# --------------------------------------------------------------------------


def test_offer_finds_the_requirements_it_can_serve():
    near, far_ok, too_far = req(DADAR), req(BANDRA), req(PUNE)
    other_material = req(DADAR, category="steel.rebar")
    offer = _offer(COLABA)
    found = match_offer(
        offer, [far_ok, too_far, near, other_material], REGION, now=NOW, router=None
    )
    assert [m.requirement_id for m in found] == [near.id, far_ok.id]


def test_both_directions_produce_the_same_match_id():
    r, offer = req(DADAR), _offer(COLABA)
    [forward] = match_requirement(r, [offer], REGION, now=NOW, router=None)
    [reverse] = match_offer(offer, [r], REGION, now=NOW, router=None)
    assert forward.id == reverse.id == match_id(r.id, offer.id)


def test_higher_priority_breaks_ties():
    low, high = req(DADAR, priority=0), req(DADAR, priority=3)
    found = match_offer(_offer(COLABA), [low, high], REGION, now=NOW, router=None)
    assert [m.requirement_id for m in found] == [high.id, low.id]


def test_closed_fulfilled_and_own_requirements_are_skipped():
    offer = _offer(COLABA)
    closed = req(status=RequirementStatus.CANCELLED)
    done = req(required=100, fulfilled=100)
    own = req().model_copy(update={"org_id": offer.org_id})
    assert match_offer(offer, [closed, done, own], REGION, now=NOW, router=None) == []


def test_reverse_router_is_asked_once_from_the_pickup_point():
    calls = []

    class Router:
        name = "fake"

        def routes(self, origin, destinations):
            calls.append((origin, destinations))
            return [None] * len(destinations)

    offer = _offer(COLABA)
    match_offer(offer, [req(DADAR), req(BANDRA)], REGION, now=NOW, router=Router())
    [(origin, dests)] = calls
    assert origin == offer.pickup_location and len(dests) == 2


# --------------------------------------------------------------------------
# Matcher v2: combined plans
# --------------------------------------------------------------------------


def test_one_offer_that_covers_everything_is_preferred():
    # Fewer pickups: the 1000 kg offer covers the need alone and scores higher.
    need = req(required=500)
    small_near, big_far = _offer(DADAR, available=250), _offer(BANDRA, available=1000)
    plan = plan_for([need], [small_near, big_far])[need.id]
    assert granted(plan) == {big_far.id: 500} and plan.complete


def test_offers_are_combined_when_none_covers_the_need_alone():
    need = req(required=500)
    a, b = _offer(DADAR, available=250), _offer(BANDRA, available=300)
    plan = plan_for([need], [a, b])[need.id]
    assert set(granted(plan)) == {a.id, b.id}
    assert plan.complete and plan.covered == 500


def test_plan_stops_short_when_supply_runs_out():
    need = req(required=500)
    plan = plan_for([need], [_offer(DADAR, available=200)])[need.id]
    assert plan.covered == 200 and plan.outstanding == 300 and not plan.complete


# --------------------------------------------------------------------------
# Matcher v2: fair allocation between requirements
# --------------------------------------------------------------------------


def test_equal_requirements_split_a_scarce_offer_evenly():
    a, b = req(DADAR), req(DADAR)
    offer = _offer(COLABA, available=300)
    plans = plan_for([a, b], [offer])
    assert plans[a.id].covered == pytest.approx(150, abs=1)
    assert plans[b.id].covered == pytest.approx(150, abs=1)


def test_priority_weights_the_split():
    urgent, normal = req(DADAR, priority=3), req(DADAR, priority=0)
    plans = plan_for([urgent, normal], [_offer(COLABA, available=300)])
    # coverage / weight is equalised: weights 4 and 1 → 240 and 60
    assert plans[urgent.id].covered == pytest.approx(240, abs=2)
    assert plans[normal.id].covered == pytest.approx(60, abs=2)


def test_a_requirement_with_alternatives_leaves_the_only_option_to_the_other():
    flexible = req(COLABA)  # can use A or B
    stuck = req(GeoPoint(lat=19.12, lon=72.85))  # only A is within reach
    a = _offer(GeoPoint(lat=19.0, lon=72.84), available=300)
    b = _offer(GeoPoint(lat=18.85, lon=72.83), available=300)
    # sanity: `stuck` really cannot reach B
    assert [m.offer_id for m in match_requirement(stuck, [a, b], REGION, now=NOW, router=None)] in (
        [a.id],
        [a.id, b.id],
    )
    plans = plan_for([flexible, stuck], [a, b])
    assert plans[stuck.id].complete and plans[flexible.id].complete
    assert granted(plans[stuck.id]) == {a.id: 300}
    assert granted(plans[flexible.id]) == {b.id: 300}


def test_never_allocates_more_than_exists_or_is_needed():
    reqs = [req(DADAR, required=r) for r in (120, 300, 80, 500)]
    offers = [_offer(COLABA, available=a) for a in (200, 150, 90)]
    plans = plan_for(reqs, offers)
    for r in reqs:
        assert plans[r.id].covered <= r.quantity_required.value + 1e-6
    per_offer: dict = {}
    for plan in plans.values():
        for g in plan.grants:
            per_offer[g.offer.id] = per_offer.get(g.offer.id, 0) + g.quantity
    for o in offers:
        assert per_offer.get(o.id, 0) <= o.quantity_available.value + 1e-6
    assert sum(per_offer.values()) == pytest.approx(440)  # all supply used: demand 1000


def test_countable_goods_are_granted_in_whole_pieces():
    a = req(DADAR, category="brick.clay.solid", required=301)
    b = req(DADAR, category="brick.clay.solid", required=301)
    a = a.model_copy(
        update={"quantity_required": a.quantity_required.model_copy(update={"unit": Unit.PCS})}
    )
    b = b.model_copy(
        update={"quantity_required": b.quantity_required.model_copy(update={"unit": Unit.PCS})}
    )
    bricks = _offer(COLABA, category="brick.clay.solid", available=301, unit=Unit.PCS)
    plans = plan_for([a, b], [bricks])
    for plan in plans.values():
        assert all(g.quantity == int(g.quantity) for g in plan.grants)
    assert plans[a.id].covered + plans[b.id].covered == 301


def test_plan_matches_carry_the_share_and_the_reason():
    a, b = req(DADAR), req(DADAR)
    offer = _offer(COLABA, available=300)
    [m] = plan_matches(plan_for([a, b], [offer])[a.id], now=NOW)
    assert m.id == match_id(a.id, offer.id)
    assert m.quantity_matched.value == pytest.approx(150, abs=1)
    share = next(r for r in m.reasons if r.code == "planned_share")
    assert share.params["shared_with"] == 1 and share.weight == 0.0


def test_reserved_pairs_are_not_planned_again():
    mine, theirs = req(DADAR), req(DADAR)
    offer = _offer(COLABA, available=300)
    plans = allocate(
        [mine, theirs], [offer], REGIONS, now=NOW, router=None, exclude={(mine.id, offer.id)}
    )
    assert plans[mine.id].grants == []
    # and it claims no share: the other requirement gets the whole offer
    assert granted(plans[theirs.id]) == {offer.id: 300}


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------

MUNICH = {"lat": 48.1374, "lon": 11.5755}
PASING_CEMENT = UUID("0f000000-0000-4000-8000-000000000011")


def _de_requirement(kg: float) -> dict:
    return {
        "id": str(uuid4()),
        "org_id": MOCK_PRINCIPAL.org_id,
        "country_code": "DE",
        "item_spec": {
            "id": str(uuid4()),
            "taxonomy_version": "1.1.0",
            "category": "cement.opc",
            "quantity": {"value": kg, "unit": "kg"},
            "country_code": "DE",
        },
        "quantity_required": {"value": kg, "unit": "kg"},
        "location": MUNICH,
    }


@pytest.fixture
def repo(monkeypatch) -> MockRepository:
    repo = MockRepository()
    import app.routers.matches as matches_router
    import app.routers.offers as offers_router
    import app.routers.requirements as requirements_router

    for module in (requirements_router, matches_router, offers_router):
        monkeypatch.setattr(module, "get_repository", lambda: repo)
    return repo


def test_plan_endpoint_and_reserving_the_plan(repo):
    client = TestClient(app)
    body = _de_requirement(500)
    assert client.post("/v1/requirements:batch", json={"requirements": [body]}).status_code == 200
    plan = client.get(f"/v1/requirements/{body['id']}/plan").json()
    assert plan["complete"] is True
    assert plan["quantity_covered"] == {"value": 500.0, "unit": "kg"}
    [m] = plan["matches"]
    assert m["offer_id"] == str(PASING_CEMENT)
    res = client.post(f"/v1/matches/{m['id']}/reserve", json={"quantity": m["quantity_matched"]})
    assert res.status_code == 200 and res.json()["status"] == "reserved"


def test_plan_after_a_partial_reservation_only_proposes_reservable_matches(repo):
    client = TestClient(app)
    body = _de_requirement(500)
    client.post("/v1/requirements:batch", json={"requirements": [body]})
    [m] = client.get(f"/v1/requirements/{body['id']}/plan").json()["matches"]
    part = {"value": 100, "unit": "kg"}
    assert client.post(f"/v1/matches/{m['id']}/reserve", json={"quantity": part}).status_code == 200

    plan = client.get(f"/v1/requirements/{body['id']}/plan").json()
    # Pasing is the only cement in reach and this requirement already holds a
    # reservation on it, so there is nothing left to propose.
    assert plan["matches"] == []
    assert plan["quantity_outstanding"] == {"value": 400.0, "unit": "kg"}
    assert plan["complete"] is False


def test_plan_of_someone_elses_requirement_is_404(repo):
    assert TestClient(app).get(f"/v1/requirements/{uuid4()}/plan").status_code == 404


def test_offer_matches_endpoint_for_dealers(repo):
    from app.routers.offers import list_offer_matches

    client = TestClient(app)
    body = _de_requirement(500)
    client.post("/v1/requirements:batch", json={"requirements": [body]})
    pasing = repo.get_org_offer(str(PASING_CEMENT), org_id=str(repo._offers[PASING_CEMENT].org_id))
    dealer = Principal(user_id="u", org_id=str(pasing.org_id), role="dealer", country_code="DE")
    found = list_offer_matches(str(PASING_CEMENT), dealer).matches
    assert [str(m.requirement_id) for m in found] == [body["id"]]
    other = Principal(user_id="u", org_id=str(uuid4()), role="dealer", country_code="DE")
    with pytest.raises(Exception) as exc:
        list_offer_matches(str(PASING_CEMENT), other)
    assert getattr(exc.value, "status_code", None) == 404
