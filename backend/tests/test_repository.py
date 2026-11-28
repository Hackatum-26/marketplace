"""Both repositories on the real fixtures in contract/fixtures/offers.json.

Every test runs against MockRepository, and against SupabaseRepository when
TEST_DATABASE_URL points at a database built from supabase/migrations and
supabase/seed.sql (e.g. `supabase db start` locally:
postgresql://postgres:postgres@127.0.0.1:54322/postgres). Each Supabase test
starts from a freshly reseeded database, so both start from the same state.

The clock is pinned so the fixture expiry dates stay valid whenever this runs.
"""

import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import MOCK_PRINCIPAL
from app.config import CONTRACT_DIR
from app.main import app
from app.repository import MockRepository
from app.schemas import (
    GeoPoint,
    ItemSpec,
    MaterialRequirement,
    Money,
    Offer,
    Quantity,
    RequirementStatus,
    Unit,
)

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
ORG = MOCK_PRINCIPAL.org_id
COLABA = GeoPoint(lat=18.9067, lon=72.8147)

# Fixture offer ids (see contract/fixtures/offers.json)
CEMENT_DADAR = UUID("0f000000-0000-4000-8000-000000000001")
CEMENT_DONATION_BANDRA = UUID("0f000000-0000-4000-8000-000000000002")
CEMENT_GRADE_43 = UUID("0f000000-0000-4000-8000-000000000003")
CEMENT_PUNE = UUID("0f000000-0000-4000-8000-000000000004")


def _cement_requirement(kg: float = 500, org_id: str = ORG) -> MaterialRequirement:
    return MaterialRequirement(
        id=uuid4(),
        org_id=UUID(org_id),
        country_code="IN",
        item_spec=ItemSpec(
            id=uuid4(),
            taxonomy_version="1.0.0",
            category="cement.opc",
            attributes={"grade": "53"},
            quantity=Quantity(value=kg, unit=Unit.KG),
            country_code="IN",
        ),
        quantity_required=Quantity(value=kg, unit=Unit.KG),
        location=COLABA,
    )


def _reseed(url: str) -> None:
    import psycopg

    seed = (CONTRACT_DIR.parent / "supabase" / "seed.sql").read_text(encoding="utf-8")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "truncate public.changes, public.matches, public.requirements, public.offers,"
            " public.org_members, public.orgs, public.regions restart identity cascade"
        )
        conn.execute(seed)


@pytest.fixture(params=["mock", "supabase"])
def repo(request):
    if request.param == "mock":
        return MockRepository(clock=lambda: NOW)
    if not TEST_DATABASE_URL:
        pytest.skip("set TEST_DATABASE_URL to run against Postgres")
    from app.supabase_repository import SupabaseRepository

    _reseed(TEST_DATABASE_URL)
    return SupabaseRepository(TEST_DATABASE_URL, clock=lambda: NOW)


def test_fixtures_load(repo):
    assert len(repo.list_offers(country_code="IN")) == 10
    assert len(repo.list_offers(country_code="DE")) == 6
    assert repo.list_offers(country_code="FR") == []


def test_german_fixtures_match_within_munich_radius(repo):
    munich = GeoPoint(lat=48.1374, lon=11.5755)
    req = MaterialRequirement(
        id=uuid4(),
        org_id=UUID(ORG),
        country_code="DE",
        item_spec=ItemSpec(
            id=uuid4(),
            taxonomy_version="1.0.0",
            category="cement.opc",
            quantity=Quantity(value=500, unit=Unit.KG),
            country_code="DE",
        ),
        quantity_required=Quantity(value=500, unit=Unit.KG),
        location=munich,
    )
    repo.upsert_requirements([req], org_id=ORG)
    matched = {m.offer_id for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    # Pasing is in, the Nuremberg depot (~150 km) is outside the 75 km DE radius
    assert matched == {UUID("0f000000-0000-4000-8000-000000000011")}


def test_upsert_is_idempotent(repo):
    req = _cement_requirement()
    assert repo.upsert_requirements([req], org_id=ORG)[0].status == "created"
    assert repo.upsert_requirements([req], org_id=ORG)[0].status == "unchanged"
    changed = req.model_copy(update={"priority": 3})
    assert repo.upsert_requirements([changed], org_id=ORG)[0].status == "updated"


def test_upsert_rejects_reusing_another_orgs_requirement_id(repo):
    dealer = "d0000000-0000-4000-8000-000000000011"  # a fixture org, so the FK holds
    theirs = _cement_requirement(org_id=dealer)
    assert repo.upsert_requirements([theirs], org_id=dealer)[0].status == "created"

    hijack = theirs.model_copy(update={"org_id": UUID(ORG), "priority": 3})
    [result] = repo.upsert_requirements([hijack], org_id=ORG)
    assert result.status == "rejected"
    assert result.error.code == "id_conflict"
    assert [r.priority for r in repo.list_requirements(org_id=dealer)] == [theirs.priority]


def test_concurrent_reservations_cannot_oversell(repo, monkeypatch):
    import threading
    import time

    import app.repository
    import app.supabase_repository

    # Hold each reservation open between reading the offer and writing it, so
    # without row locks both would read 250 kg free and both would succeed.
    for module in (app.repository, app.supabase_repository):
        real = module.apply_reservation

        def slow(*args, _real=real, **kwargs):
            time.sleep(0.3)
            return _real(*args, **kwargs)

        monkeypatch.setattr(module, "apply_reservation", slow)

    reqs = [_cement_requirement(kg=250), _cement_requirement(kg=250)]
    repo.upsert_requirements(reqs, org_id=ORG)
    on_donation = [
        next(
            m
            for m in repo.list_matches(str(r.id), org_id=ORG, limit=20)
            if m.offer_id == CEMENT_DONATION_BANDRA
        )
        for r in reqs
    ]

    # The donation has 250 kg; two charities race for 200 kg each.
    start = threading.Barrier(len(on_donation))
    outcomes = []

    def reserve(match):
        start.wait()
        try:
            repo.reserve_match(str(match.id), Quantity(value=200, unit=Unit.KG), org_id=ORG)
            outcomes.append(200)
        except HTTPException as exc:
            outcomes.append(exc.status_code)

    threads = [threading.Thread(target=reserve, args=(m,)) for m in on_donation]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(outcomes) == [200, 409]
    [donation] = [o for o in repo.list_offers(country_code="IN") if o.id == CEMENT_DONATION_BANDRA]
    assert donation.quantity_reserved.value == 200


def test_upsert_rejects_other_orgs_requirement(repo):
    req = _cement_requirement(org_id=str(uuid4()))
    [result] = repo.upsert_requirements([req], org_id=ORG)
    assert result.status == "rejected"
    assert result.error.code == "org_mismatch"


def test_matches_filter_fixture_offers(repo):
    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    matched = {m.offer_id for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    # grade 43 fails attributes, Pune fails radius, other categories fail category
    assert matched == {CEMENT_DADAR, CEMENT_DONATION_BANDRA}


def test_other_org_cannot_see_requirement(repo):
    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    with pytest.raises(HTTPException) as exc:
        repo.list_matches(str(req.id), org_id=str(uuid4()), limit=20)
    assert exc.value.status_code == 404


def test_unknown_ids_404(repo):
    for call in (
        lambda: repo.list_matches("not-a-uuid", org_id=ORG, limit=20),
        lambda: repo.list_matches(str(uuid4()), org_id=ORG, limit=20),
        lambda: repo.reserve_match(str(uuid4()), Quantity(value=1, unit=Unit.KG), org_id=ORG),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404


def test_reserve_flow_fulfils_requirement(repo):
    req = _cement_requirement(kg=500)
    repo.upsert_requirements([req], org_id=ORG)

    # 1. Reserve the whole 250 kg donation.
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    donation = matches[CEMENT_DONATION_BANDRA]
    assert donation.quantity_matched.value == 250
    reserved = repo.reserve_match(str(donation.id), Quantity(value=250, unit=Unit.KG), org_id=ORG)
    assert reserved.status == "reserved"
    assert reserved.offer.status == "reserved"  # nothing left on it

    # 2. Re-list: donation is gone, Dadar now only needs to cover the other 250.
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    assert set(matches) == {CEMENT_DADAR}
    assert matches[CEMENT_DADAR].quantity_matched.value == 250

    # 3. Reserve that; requirement is fulfilled and gets no more matches.
    repo.reserve_match(str(matches[CEMENT_DADAR].id), Quantity(value=250, unit=Unit.KG), org_id=ORG)
    stored = {r.id: r for r in repo.list_requirements(org_id=ORG)}
    assert stored[req.id].status == "fulfilled"
    assert repo.list_matches(str(req.id), org_id=ORG, limit=20) == []


def test_reserve_conflicts(repo):
    req = _cement_requirement(kg=500)
    repo.upsert_requirements([req], org_id=ORG)
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    donation = matches[CEMENT_DONATION_BANDRA]

    def status_of(qty: float, mid=donation.id, unit=Unit.KG) -> int:
        with pytest.raises(HTTPException) as exc:
            repo.reserve_match(str(mid), Quantity(value=qty, unit=unit), org_id=ORG)
        return exc.value.status_code

    assert status_of(300) == 409  # donation only has 250
    assert status_of(0) == 409
    assert status_of(1, unit=Unit.M2) == 409  # wrong dimension

    repo.reserve_match(str(donation.id), Quantity(value=100, unit=Unit.KG), org_id=ORG)
    assert status_of(50) == 409  # same match twice


def test_end_to_end_over_http(repo, monkeypatch):
    """The demo loop through the real routes: post requirement → matches → reserve."""
    import app.routers.matches as matches_router
    import app.routers.requirements as requirements_router

    monkeypatch.setattr(requirements_router, "get_repository", lambda: repo)
    monkeypatch.setattr(matches_router, "get_repository", lambda: repo)
    client = TestClient(app)

    req = _cement_requirement(kg=250)
    body = {"requirements": [req.model_dump(mode="json")]}
    assert (
        client.post("/v1/requirements:batch", json=body).json()["results"][0]["status"] == "created"
    )

    res = client.get(f"/v1/requirements/{req.id}/matches")
    assert res.status_code == 200
    matches = res.json()["matches"]
    assert matches and all(m["reasons"] for m in matches)

    top = matches[0]
    res = client.post(
        f"/v1/matches/{top['id']}/reserve", json={"quantity": {"value": 250, "unit": "kg"}}
    )
    assert res.status_code == 200
    assert res.json()["status"] == "reserved"
    assert client.get(f"/v1/requirements/{req.id}/matches").json()["matches"] == []


# --------------------------------------------------------------------------
# Change feed
# --------------------------------------------------------------------------


def _all_changes(repo, org=ORG, since=None):
    out = []
    while True:
        page = repo.get_changes(since=since, org_id=org, limit=4)
        out += page.changes
        since = page.next_cursor
        if not page.has_more:
            return out, since


def test_initial_snapshot_contains_all_offers(repo):
    changes, _ = _all_changes(repo)
    assert [c.entity for c in changes] == ["offer"] * 16
    assert all(c.op == "create" and c.payload for c in changes)


def test_cursor_resumes_where_it_left_off(repo):
    _, cursor = _all_changes(repo)
    assert repo.get_changes(since=cursor, org_id=ORG, limit=100).changes == []

    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    new = repo.get_changes(since=cursor, org_id=ORG, limit=100).changes
    assert [(c.entity, c.op, c.entity_id) for c in new] == [("requirement", "create", req.id)]


def test_other_org_does_not_see_my_requirements(repo):
    repo.upsert_requirements([_cement_requirement()], org_id=ORG)
    theirs, _ = _all_changes(repo, org=str(uuid4()))
    assert {c.entity for c in theirs} == {"offer"}


def test_reserve_emits_offer_requirement_and_match_updates(repo):
    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    donation = next(
        m
        for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)
        if m.offer_id == CEMENT_DONATION_BANDRA
    )
    _, cursor = _all_changes(repo)
    repo.reserve_match(str(donation.id), Quantity(value=250, unit=Unit.KG), org_id=ORG)
    new = repo.get_changes(since=cursor, org_id=ORG, limit=100).changes
    assert [(c.entity, c.op) for c in new] == [
        ("offer", "update"),
        ("requirement", "update"),
        ("match", "update"),
    ]
    assert new[0].payload["status"] == "reserved"


# --------------------------------------------------------------------------
# Dealer side
# --------------------------------------------------------------------------

DEALER_BANDRA = "d0000000-0000-4000-8000-000000000002"  # owns the 250 kg donation
DEALER_DADAR = "d0000000-0000-4000-8000-000000000001"
DEALER_MUNICH = "d0000000-0000-4000-8000-000000000011"


def _new_offer(org_id: str = DEALER_MUNICH, kg: float = 400) -> Offer:
    return Offer(
        id=uuid4(),
        org_id=UUID(org_id),
        country_code="DE",
        item_spec=ItemSpec(
            id=uuid4(),
            taxonomy_version="1.0.0",
            category="cement.opc",
            quantity=Quantity(value=kg, unit=Unit.KG),
            country_code="DE",
            description="Pallet of CEM II left over from a renovation",
        ),
        quantity_available=Quantity(value=kg, unit=Unit.KG),
        price=Money(amount_minor=4500, currency="EUR"),
        pickup_location=GeoPoint(lat=48.1374, lon=11.5755),
        status="draft",  # the server decides: new listings start active
    )


def test_create_offer_lists_it_and_publishes_it(repo):
    offer = _new_offer()
    stored = repo.create_offer(offer, org_id=DEALER_MUNICH)
    assert stored.status == "active"
    assert stored.quantity_reserved is None

    assert offer.id in {o.id for o in repo.list_org_offers(org_id=DEALER_MUNICH)}
    assert offer.id not in {o.id for o in repo.list_org_offers(org_id=DEALER_DADAR)}
    assert offer.id in {o.id for o in repo.list_offers(country_code="DE")}

    # Offers are public: a stranger's sync sees the new listing.
    theirs, _ = _all_changes(repo, org=str(uuid4()))
    assert ("offer", "create", offer.id) in [(c.entity, c.op, c.entity_id) for c in theirs]


def test_create_offer_rejects_duplicates_and_other_orgs(repo):
    offer = _new_offer()
    repo.create_offer(offer, org_id=DEALER_MUNICH)
    for call, code in (
        (lambda: repo.create_offer(offer, org_id=DEALER_MUNICH), 409),
        (lambda: repo.create_offer(_new_offer(), org_id=DEALER_DADAR), 403),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == code


def test_dealer_sees_and_confirms_a_reservation(repo):
    req = _cement_requirement(kg=500)
    repo.upsert_requirements([req], org_id=ORG)
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    donation = matches[CEMENT_DONATION_BANDRA]
    assert repo.list_reservations(org_id=DEALER_BANDRA) == []  # proposals aren't reservations

    repo.reserve_match(str(donation.id), Quantity(value=250, unit=Unit.KG), org_id=ORG)

    [reservation] = repo.list_reservations(org_id=DEALER_BANDRA)
    assert (reservation.id, reservation.status) == (donation.id, "reserved")
    assert reservation.offer.id == CEMENT_DONATION_BANDRA
    assert repo.list_reservations(org_id=DEALER_DADAR) == []

    _, cursor = _all_changes(repo)
    assert repo.confirm_match(str(donation.id), org_id=DEALER_BANDRA).status == "confirmed"
    assert [r.status for r in repo.list_reservations(org_id=DEALER_BANDRA)] == ["confirmed"]

    # The charity's sync learns the dealer accepted.
    new = repo.get_changes(since=cursor, org_id=ORG, limit=100).changes
    assert [(c.entity, c.op, c.payload["status"]) for c in new] == [
        ("match", "update", "confirmed")
    ]


def test_confirm_rules(repo):
    req = _cement_requirement(kg=500)
    repo.upsert_requirements([req], org_id=ORG)
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    donation, dadar = matches[CEMENT_DONATION_BANDRA], matches[CEMENT_DADAR]
    repo.reserve_match(str(donation.id), Quantity(value=250, unit=Unit.KG), org_id=ORG)

    def status_of(match_id, org_id) -> int:
        with pytest.raises(HTTPException) as exc:
            repo.confirm_match(str(match_id), org_id=org_id)
        return exc.value.status_code

    assert status_of(donation.id, DEALER_DADAR) == 404  # not your offer
    assert status_of(donation.id, ORG) == 404  # the charity can't confirm its own
    assert status_of(dadar.id, DEALER_DADAR) == 409  # only proposed, never reserved
    assert status_of(uuid4(), DEALER_BANDRA) == 404
    assert status_of("not-a-uuid", DEALER_BANDRA) == 404
    repo.confirm_match(str(donation.id), org_id=DEALER_BANDRA)
    assert status_of(donation.id, DEALER_BANDRA) == 409  # already confirmed


def test_bad_cursor_is_400(repo):
    for bad in ("abc", "-1"):
        with pytest.raises(HTTPException) as exc:
            repo.get_changes(since=bad, org_id=ORG, limit=10)
        assert exc.value.status_code == 400


def test_requirement_reservations_show_what_was_reserved_from_whom(repo):
    req = _cement_requirement(kg=500)
    repo.upsert_requirements([req], org_id=ORG)
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    assert repo.list_requirement_reservations(str(req.id), org_id=ORG) == []  # proposals only

    donation, dadar = matches[CEMENT_DONATION_BANDRA], matches[CEMENT_DADAR]
    repo.reserve_match(str(donation.id), Quantity(value=250, unit=Unit.KG), org_id=ORG)
    repo.reserve_match(str(dadar.id), Quantity(value=100, unit=Unit.KG), org_id=ORG)
    repo.confirm_match(str(donation.id), org_id=DEALER_BANDRA)

    got = {m.offer_id: m for m in repo.list_requirement_reservations(str(req.id), org_id=ORG)}
    assert set(got) == {CEMENT_DONATION_BANDRA, CEMENT_DADAR}
    assert got[CEMENT_DONATION_BANDRA].status == "confirmed"
    assert got[CEMENT_DADAR].status == "reserved"
    assert got[CEMENT_DADAR].quantity_matched.value == 100
    assert str(got[CEMENT_DONATION_BANDRA].offer.org_id) == DEALER_BANDRA  # from whom

    # Another requirement of the same org doesn't pick these up.
    other = _cement_requirement(kg=50)
    repo.upsert_requirements([other], org_id=ORG)
    assert repo.list_requirement_reservations(str(other.id), org_id=ORG) == []


def test_requirement_reservations_are_private_to_the_requester(repo):
    req = _cement_requirement(kg=500)
    repo.upsert_requirements([req], org_id=ORG)
    for rid, org in ((str(req.id), DEALER_BANDRA), (str(uuid4()), ORG), ("not-a-uuid", ORG)):
        with pytest.raises(HTTPException) as exc:
            repo.list_requirement_reservations(rid, org_id=org)
        assert exc.value.status_code == 404


# --------------------------------------------------------------------------
# Matcher v2 / reverse matching reads (B2, D14/D15) — run on both stores, so
# CI's api-postgres job exercises the SQL (status is an enum column).
# --------------------------------------------------------------------------


def test_open_requirements_spans_orgs_and_skips_closed(repo):
    other_org = "d0000000-0000-4000-8000-000000000001"  # seeded, so the FK holds
    mine, theirs = _cement_requirement(), _cement_requirement(org_id=other_org)
    repo.upsert_requirements([mine], org_id=ORG)
    repo.upsert_requirements([theirs], org_id=str(theirs.org_id))
    done = _cement_requirement().model_copy(update={"status": RequirementStatus.FULFILLED})
    repo.upsert_requirements([done], org_id=ORG)
    found = {r.id for r in repo.open_requirements(country_code="IN")}
    assert {mine.id, theirs.id} <= found
    assert done.id not in found
    assert all(r.country_code == "DE" for r in repo.open_requirements(country_code="DE"))


def test_get_requirement_is_owner_only(repo):
    req = _cement_requirement()
    repo.upsert_requirements([req], org_id=ORG)
    assert repo.get_requirement(str(req.id), org_id=ORG).id == req.id
    with pytest.raises(HTTPException) as exc:
        repo.get_requirement(str(req.id), org_id=str(uuid4()))
    assert exc.value.status_code == 404


def test_get_org_offer_is_owner_only(repo):
    offer = next(o for o in repo.list_offers(country_code="IN") if o.id == CEMENT_DADAR)
    assert repo.get_org_offer(str(CEMENT_DADAR), org_id=str(offer.org_id)).id == CEMENT_DADAR
    for org in (str(uuid4()), "not-a-uuid"):
        with pytest.raises(HTTPException) as exc:
            repo.get_org_offer(str(CEMENT_DADAR), org_id=org)
        assert exc.value.status_code == 404


def test_reserved_pairs_lists_reserved_matches_in_the_country(repo):
    req = _cement_requirement(kg=100)
    repo.upsert_requirements([req], org_id=ORG)
    assert not any(r == req.id for r, _ in repo.reserved_pairs(country_code="IN"))
    matches = {m.offer_id: m for m in repo.list_matches(str(req.id), org_id=ORG, limit=20)}
    repo.reserve_match(str(matches[CEMENT_DADAR].id), Quantity(value=50, unit=Unit.KG), org_id=ORG)
    pairs = repo.reserved_pairs(country_code="in")
    assert (req.id, CEMENT_DADAR) in pairs
    # proposals that were never reserved are not in it
    assert all((req.id, oid) not in pairs for oid in matches if oid != CEMENT_DADAR)
    assert (req.id, CEMENT_DADAR) not in repo.reserved_pairs(country_code="DE")


# --------------------------------------------------------------------------
# Candidate pre-filter: the stores narrow what the matcher sees (category,
# status, expiry, stock, radius) on their indexes, and must never drop a pair
# the matcher itself would keep. Runs on both stores, so the PostGIS SQL is
# checked against the matcher's haversine.
# --------------------------------------------------------------------------


def _requirement_at(country, category, unit, location, value=100.0) -> MaterialRequirement:
    return MaterialRequirement(
        id=uuid4(),
        org_id=UUID(ORG),
        country_code=country,
        item_spec=ItemSpec(
            id=uuid4(),
            taxonomy_version="1.1.0",
            category=category,
            quantity=Quantity(value=value, unit=unit),
            country_code=country,
        ),
        quantity_required=Quantity(value=value, unit=unit),
        location=location,
    )


def _offer_at(lat: float, lon: float, *, org_id: str = DEALER_MUNICH) -> Offer:
    base = _new_offer(org_id)
    return base.model_copy(update={"pickup_location": GeoPoint(lat=lat, lon=lon)})


def test_candidate_offers_drop_nothing_the_matcher_keeps(repo):
    from app.contract_store import load_region
    from app.matching.scoring import match_requirement

    places = {
        "IN": [
            COLABA,
            GeoPoint(lat=19.0596, lon=72.8295),
            GeoPoint(lat=18.5204, lon=73.8567),
            None,
        ],
        "DE": [GeoPoint(lat=48.1374, lon=11.5755), GeoPoint(lat=49.4521, lon=11.0767), None],
    }
    checked = 0
    for country, locations in places.items():
        region = load_region(country)
        everything = repo.list_offers(country_code=country)
        kinds = {(o.item_spec.category, o.quantity_available.unit) for o in everything}
        for category, unit in sorted(kinds):
            for loc in locations:
                req = _requirement_at(country, category, unit, loc)
                full = match_requirement(req, everything, region, 100, now=NOW, router=None)
                narrowed = repo.candidate_offers(req, radius_m=region.match_radius_m)
                assert {o.id for o in narrowed} <= {o.id for o in everything}
                fast = match_requirement(req, narrowed, region, 100, now=NOW, router=None)
                assert [m.id for m in fast] == [m.id for m in full], (country, category, loc)
                checked += 1
    assert checked > 10


def test_candidate_offers_filter_on_category_and_radius(repo):
    req = _cement_requirement()  # Colaba, IN, 50 km radius
    found = {o.id for o in repo.candidate_offers(req, radius_m=50_000)}
    assert CEMENT_DADAR in found
    assert CEMENT_PUNE not in found  # ~120 km away
    assert all(
        o.item_spec.category == "cement.opc" for o in repo.candidate_offers(req, radius_m=50_000)
    )
    # no location: no radius cut
    nowhere = req.model_copy(update={"location": None})
    assert CEMENT_PUNE in {o.id for o in repo.candidate_offers(nowhere, radius_m=50_000)}


def test_candidate_offers_keep_an_offer_just_inside_the_radius(repo):
    import math

    from app.contract_store import load_region
    from app.matching.scoring import EARTH_RADIUS_M, match_requirement

    region = load_region("DE")
    munich = GeoPoint(lat=48.1374, lon=11.5755)
    radius = region.match_radius_m
    inside = math.degrees((radius - 50) / EARTH_RADIUS_M)
    outside = math.degrees((radius * 1.1) / EARTH_RADIUS_M)
    near_edge = repo.create_offer(_offer_at(munich.lat + inside, munich.lon), org_id=DEALER_MUNICH)
    too_far = repo.create_offer(_offer_at(munich.lat + outside, munich.lon), org_id=DEALER_MUNICH)
    req = _requirement_at("DE", "cement.opc", Unit.KG, munich)

    found = {o.id for o in repo.candidate_offers(req, radius_m=radius)}
    assert near_edge.id in found and too_far.id not in found
    kept = match_requirement(req, [near_edge], region, now=NOW, router=None)
    assert [m.offer_id for m in kept] == [near_edge.id]


def test_open_requirements_filter_on_category_and_radius(repo):
    near = _cement_requirement()  # Colaba
    far = _cement_requirement().model_copy(update={"location": GeoPoint(lat=18.5204, lon=73.8567)})
    nowhere = _cement_requirement().model_copy(update={"location": None})
    bricks = _requirement_at("IN", "brick.clay.solid", Unit.PCS, COLABA)
    repo.upsert_requirements([near, far, nowhere, bricks], org_id=ORG)

    cement = {r.id for r in repo.open_requirements(country_code="IN", category="cement.opc")}
    assert {near.id, far.id, nowhere.id} <= cement and bricks.id not in cement

    dadar = GeoPoint(lat=19.0176, lon=72.8562)
    reach = {
        r.id
        for r in repo.open_requirements(
            country_code="IN", category="cement.opc", near=dadar, radius_m=50_000
        )
    }
    # within reach, or no location to rule it out
    assert near.id in reach and nowhere.id in reach and far.id not in reach
