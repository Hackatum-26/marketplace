"""Data access behind one Protocol so Team A can integrate before Supabase is live.

DATA_BACKEND=mock serves contract/fixtures/ from memory; DATA_BACKEND=supabase
persists in Postgres (app.supabase_repository). Both satisfy the same Protocol
and share the reservation rules below, so swapping one for the other is a
config change and never an app change.
"""

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from typing import Protocol
from uuid import UUID

from fastapi import HTTPException, status

from app.config import get_settings
from app.contract_store import load_fixture, load_region
from app.matching.scoring import (
    _utc,
    haversine_m,
    match_requirement,
    offer_remaining,
    requirement_outstanding,
)
from app.normalise import convert_quantity
from app.schemas import (
    ApiError,
    BatchItemResult,
    ChangeEvent,
    ChangesPage,
    GeoPoint,
    Match,
    MatchStatus,
    MaterialRequirement,
    Offer,
    OfferStatus,
    Quantity,
    RequirementStatus,
)


class Repository(Protocol):
    def upsert_requirements(
        self, requirements: list[MaterialRequirement], *, org_id: str
    ) -> list[BatchItemResult]: ...

    def list_matches(self, requirement_id: str, *, org_id: str, limit: int) -> list[Match]: ...

    def reserve_match(self, match_id: str, quantity: Quantity, *, org_id: str) -> Match: ...

    def get_changes(self, *, since: str | None, org_id: str, limit: int) -> ChangesPage: ...

    def list_offers(self, *, country_code: str, category: str | None = None) -> list[Offer]: ...

    def candidate_offers(self, requirement: MaterialRequirement, *, radius_m: int) -> list[Offer]:
        """The offers that could pass the matcher's hard constraints for this
        requirement: same country and category, active, not expired, something
        left, and a straight line within `radius_m` (plus RADIUS_SLACK). A
        superset on purpose: the matcher still decides. Exists so the database
        filters on its indexes instead of the matcher loading every offer."""
        ...

    def list_requirements(self, *, org_id: str) -> list[MaterialRequirement]: ...

    def list_requirement_reservations(self, requirement_id: str, *, org_id: str) -> list[Match]: ...

    # Dealer side — used by the web app, additive to the frozen contract.

    def list_org_offers(self, *, org_id: str) -> list[Offer]: ...

    def create_offer(self, offer: Offer, *, org_id: str) -> Offer: ...

    def list_reservations(self, *, org_id: str) -> list[Match]: ...

    def confirm_match(self, match_id: str, *, org_id: str) -> Match: ...

    # Matcher v2 and reverse matching (B2, decisions D14/D15) — web additions.

    def get_requirement(self, requirement_id: str, *, org_id: str) -> MaterialRequirement:
        """One of the caller's requirements; someone else's is 404."""
        ...

    def get_org_offer(self, offer_id: str, *, org_id: str) -> Offer:
        """One of the caller's offers; someone else's is 404."""
        ...

    def open_requirements(
        self,
        *,
        country_code: str,
        category: str | None = None,
        near: GeoPoint | None = None,
        radius_m: int | None = None,
    ) -> list[MaterialRequirement]:
        """Every open or partially matched requirement in the country, across
        orgs; optionally only one category, and only those within `radius_m`
        (plus RADIUS_SLACK) of `near` or with no location. Server-side only:
        the matcher needs the competition to share offers fairly; callers
        never get other orgs' requirements returned."""
        ...

    def reserved_pairs(self, *, country_code: str) -> set[tuple[UUID, UUID]]:
        """(requirement id, offer id) of every reserved or confirmed match in
        the country, across orgs. Server-side only, for the v2 allocator:
        those pairs cannot be reserved again."""
        ...


OPEN_REQUIREMENT_STATUSES = (RequirementStatus.OPEN, RequirementStatus.PARTIALLY_MATCHED)

# Radius pre-filters in the stores widen the radius a little: PostGIS and the
# matcher's haversine round differently, and the pre-filter must never drop a
# pair the matcher would keep. The matcher applies the exact radius.
RADIUS_SLACK = 1.02


_NOTHING = Quantity(value=0, unit="kg")  # stand-in for "nothing reserved"


def _within(a: GeoPoint, b: GeoPoint, radius_m: int) -> bool:
    return haversine_m(a.lat, a.lon, b.lat, b.lon) <= radius_m * RADIUS_SLACK


RESERVATION_STATUSES = (MatchStatus.RESERVED, MatchStatus.CONFIRMED)


def new_offer(offer: Offer, org_id: str, now: datetime) -> Offer:
    """Normalise a dealer's new listing. The server owns status and timestamps,
    and a listing starts with nothing reserved."""
    if str(offer.org_id) != str(org_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="offer org_id does not match the caller's org",
        )
    return offer.model_copy(
        update={
            "status": OfferStatus.ACTIVE,
            "quantity_reserved": None,
            "created_at": now,
            "updated_at": now,
        }
    )


def confirmed(match: Match) -> Match:
    """The dealer's half of the handshake: only a reserved match can be confirmed."""
    if match.status != MatchStatus.RESERVED:
        raise _conflict(f"match is {match.status}, only a reserved match can be confirmed")
    return match.model_copy(update={"status": MatchStatus.CONFIRMED})


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(str(value))
    except ValueError:
        return None


def _rejected(req: MaterialRequirement, code: str, message: str) -> BatchItemResult:
    return BatchItemResult(
        id=req.id,
        status="rejected",
        error=ApiError(code=code, message=message, i18n_key=f"error.{code}"),
    )


def org_mismatch(req: MaterialRequirement) -> BatchItemResult:
    return _rejected(req, "org_mismatch", "requirement org_id does not match the caller's org")


def id_conflict(req: MaterialRequirement) -> BatchItemResult:
    # Another org already owns this id. Rejecting keeps one org from
    # overwriting another's requirement by reusing its id.
    return _rejected(req, "id_conflict", "requirement id is already in use")


def parse_cursor(since: str | None) -> int:
    """The change-feed cursor is opaque to clients; here it is a sequence number."""
    if since in (None, ""):
        return 0
    invalid = HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid cursor")
    try:
        after = int(since)
    except ValueError as exc:
        raise invalid from exc
    if after < 0:
        raise invalid
    return after


def apply_reservation(
    match: Match,
    req: MaterialRequirement,
    offer: Offer,
    quantity: Quantity,
    now: datetime,
) -> tuple[Offer, MaterialRequirement, Match]:
    """Validate a reservation and return the updated offer, requirement and match.

    Pure, so the in-memory and Postgres repositories enforce identical rules.
    Raises 409 when the match, offer or requirement can't take the quantity.
    """
    if match.status != MatchStatus.PROPOSED:
        raise _conflict(f"match is already {match.status}")

    req_unit = req.quantity_required.unit
    try:
        wanted = convert_quantity(quantity, req_unit).value
    except ValueError as exc:
        raise _conflict(str(exc)) from exc
    if wanted <= 0:
        raise _conflict("quantity must be positive")

    remaining = offer_remaining(offer, req_unit) or 0.0
    if offer.status != OfferStatus.ACTIVE or wanted > remaining:
        raise _conflict("offer no longer has that quantity available")
    if wanted > requirement_outstanding(req):
        raise _conflict("quantity exceeds what the requirement still needs")

    # Offer: add to reserved, in the offer's own unit.
    offer_unit = offer.quantity_available.unit
    reserved_before = (
        convert_quantity(offer.quantity_reserved, offer_unit).value
        if offer.quantity_reserved
        else 0.0
    )
    reserved_after = (
        reserved_before
        + convert_quantity(Quantity(value=wanted, unit=req_unit), offer_unit).value
    )
    offer = offer.model_copy(
        update={
            "quantity_reserved": Quantity(value=reserved_after, unit=offer_unit),
            "status": (
                OfferStatus.RESERVED
                if reserved_after >= offer.quantity_available.value
                else OfferStatus.ACTIVE
            ),
            "updated_at": now,
        }
    )

    # Requirement: a reservation counts toward fulfilment.
    fulfilled_before = (
        convert_quantity(req.quantity_fulfilled, req_unit).value if req.quantity_fulfilled else 0.0
    )
    fulfilled_after = fulfilled_before + wanted
    req = req.model_copy(
        update={
            "quantity_fulfilled": Quantity(value=fulfilled_after, unit=req_unit),
            "status": (
                RequirementStatus.FULFILLED
                if fulfilled_after >= req.quantity_required.value
                else RequirementStatus.PARTIALLY_MATCHED
            ),
            "updated_at": now,
        }
    )

    match = match.model_copy(
        update={
            "status": MatchStatus.RESERVED,
            "quantity_matched": Quantity(value=wanted, unit=req_unit),
            "offer": offer,
        }
    )
    return offer, req, match


class MockRepository:
    """In-memory store seeded from contract/fixtures/. Owned by B2.

    State lives for the life of the process, which is enough for Team A to
    integrate and for the demo loop. Tenant isolation mirrors RLS: a
    requirement from another org is reported as not found, never as forbidden,
    so its existence does not leak.
    """

    def __init__(
        self,
        offers: list[Offer] | None = None,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._clock = clock
        if offers is None:
            offers = [Offer.model_validate(o) for o in load_fixture("offers")]
        self._offers: dict[UUID, Offer] = {o.id: o for o in offers}
        self._requirements: dict[UUID, MaterialRequirement] = {}
        self._matches: dict[UUID, Match] = {}
        self._lock = threading.Lock()
        # Append-only change log for /v1/changes: (seq, visible_to_org, event).
        # visible_to_org None = public (offers are marketplace listings).
        self._log: list[tuple[int, str | None, ChangeEvent]] = []
        for offer in self._offers.values():
            self._record("offer", offer, "create", org_id=None)

    def _record(self, entity: str, obj, op: str, *, org_id: str | None) -> None:
        seq = len(self._log) + 1
        event = ChangeEvent(
            cursor=str(seq),
            entity=entity,
            entity_id=obj.id,
            op=op,
            occurred_at=self._clock(),
            payload=obj.model_dump(mode="json"),
        )
        self._log.append((seq, org_id, event))

    # -- requirements -------------------------------------------------------

    def upsert_requirements(
        self, requirements: list[MaterialRequirement], *, org_id: str
    ) -> list[BatchItemResult]:
        now = self._clock()
        results = []
        with self._lock:
            for req in requirements:
                if str(req.org_id) != str(org_id):
                    results.append(org_mismatch(req))
                    continue

                existing = self._requirements.get(req.id)
                if existing is not None and str(existing.org_id) != str(org_id):
                    results.append(id_conflict(req))
                elif existing is None:
                    stored = req.model_copy(update={"created_at": now, "updated_at": now})
                    self._requirements[req.id] = stored
                    self._record("requirement", stored, "create", org_id=str(org_id))
                    results.append(BatchItemResult(id=req.id, status="created"))
                elif same_content(existing, req):
                    results.append(BatchItemResult(id=req.id, status="unchanged"))
                else:
                    stored = req.model_copy(
                        update={"created_at": existing.created_at, "updated_at": now}
                    )
                    self._requirements[req.id] = stored
                    self._record("requirement", stored, "update", org_id=str(org_id))
                    results.append(BatchItemResult(id=req.id, status="updated"))
        return results

    def _owned_requirement(self, requirement_id: str | UUID, org_id: str) -> MaterialRequirement:
        rid = _parse_uuid(requirement_id)
        req = self._requirements.get(rid) if rid else None
        if req is None or str(req.org_id) != str(org_id):
            raise _not_found("requirement")
        return req

    # -- offers -------------------------------------------------------------

    def list_offers(self, *, country_code: str, category: str | None = None) -> list[Offer]:
        code = country_code.upper()
        return [
            o
            for o in self._offers.values()
            if o.country_code == code and (category is None or o.item_spec.category == category)
        ]

    def candidate_offers(self, requirement: MaterialRequirement, *, radius_m: int) -> list[Offer]:
        now = self._clock()
        loc = requirement.location
        return [
            o
            for o in self.list_offers(
                country_code=requirement.country_code, category=requirement.item_spec.category
            )
            if o.status == OfferStatus.ACTIVE
            and (o.available_until is None or _utc(o.available_until) > now)
            and o.quantity_available.value > (o.quantity_reserved or _NOTHING).value
            and (loc is None or _within(loc, o.pickup_location, radius_m))
        ]

    def list_requirements(self, *, org_id: str) -> list[MaterialRequirement]:
        with self._lock:
            return [r for r in self._requirements.values() if str(r.org_id) == str(org_id)]

    # -- matches ------------------------------------------------------------

    def list_matches(self, requirement_id: str, *, org_id: str, limit: int) -> list[Match]:
        with self._lock:
            req = self._owned_requirement(requirement_id, org_id)
            region = load_region(req.country_code)
            proposals = match_requirement(
                req,
                self.candidate_offers(req, radius_m=region.match_radius_m),
                region,
                limit,
                now=self._clock(),
            )
            for m in proposals:
                stored = self._matches.get(m.id)
                # Never downgrade a reservation back to a proposal.
                if stored is None or stored.status == MatchStatus.PROPOSED:
                    self._matches[m.id] = m
                if stored is None:
                    self._record("match", m, "create", org_id=str(req.org_id))
            return proposals

    def reserve_match(self, match_id: str, quantity: Quantity, *, org_id: str) -> Match:
        with self._lock:
            mid = _parse_uuid(match_id)
            match = self._matches.get(mid) if mid else None
            if match is None:
                raise _not_found("match")
            req = self._owned_requirement(match.requirement_id, org_id)
            offer, req, match = apply_reservation(
                match, req, self._offers[match.offer_id], quantity, self._clock()
            )

            self._offers[offer.id] = offer
            self._record("offer", offer, "update", org_id=None)
            self._requirements[req.id] = req
            self._record("requirement", req, "update", org_id=str(req.org_id))
            self._matches[match.id] = match
            self._record("match", match, "update", org_id=str(req.org_id))
            return match

    # -- dealer side --------------------------------------------------------

    def list_org_offers(self, *, org_id: str) -> list[Offer]:
        with self._lock:
            return [o for o in self._offers.values() if str(o.org_id) == str(org_id)]

    # -- matcher v2 / reverse matching --------------------------------------

    def get_requirement(self, requirement_id: str, *, org_id: str) -> MaterialRequirement:
        with self._lock:
            return self._owned_requirement(requirement_id, org_id)

    def get_org_offer(self, offer_id: str, *, org_id: str) -> Offer:
        oid = _parse_uuid(offer_id)
        with self._lock:
            offer = self._offers.get(oid) if oid else None
        if offer is None or str(offer.org_id) != str(org_id):
            raise _not_found("offer")
        return offer

    def open_requirements(
        self,
        *,
        country_code: str,
        category: str | None = None,
        near: GeoPoint | None = None,
        radius_m: int | None = None,
    ) -> list[MaterialRequirement]:
        code = country_code.upper()
        with self._lock:
            return [
                r
                for r in self._requirements.values()
                if r.country_code == code
                and r.status in OPEN_REQUIREMENT_STATUSES
                and (category is None or r.item_spec.category == category)
                and (
                    near is None
                    or radius_m is None
                    or r.location is None
                    or _within(near, r.location, radius_m)
                )
            ]

    def reserved_pairs(self, *, country_code: str) -> set[tuple[UUID, UUID]]:
        code = country_code.upper()
        with self._lock:
            return {
                (m.requirement_id, m.offer_id)
                for m in self._matches.values()
                if m.status in RESERVATION_STATUSES
                and self._offers[m.offer_id].country_code == code
            }

    def create_offer(self, offer: Offer, *, org_id: str) -> Offer:
        with self._lock:
            stored = new_offer(offer, org_id, self._clock())
            if stored.id in self._offers:
                raise _conflict("offer id already exists")
            self._offers[stored.id] = stored
            self._record("offer", stored, "create", org_id=None)
            return stored

    def list_requirement_reservations(self, requirement_id: str, *, org_id: str) -> list[Match]:
        """What has been reserved for one of the caller's requirements, and from
        whom: reserved and confirmed matches, offer embedded."""
        with self._lock:
            req = self._owned_requirement(requirement_id, org_id)
            rows = [
                m.model_copy(update={"offer": self._offers[m.offer_id]})
                for m in self._matches.values()
                if m.requirement_id == req.id and m.status in RESERVATION_STATUSES
            ]
            return sorted(rows, key=lambda m: str(m.id))

    def list_reservations(self, *, org_id: str) -> list[Match]:
        """Matches against the caller's offers that a charity has reserved."""
        with self._lock:
            return [
                m.model_copy(update={"offer": self._offers[m.offer_id]})
                for m in self._matches.values()
                if m.status in RESERVATION_STATUSES
                and str(self._offers[m.offer_id].org_id) == str(org_id)
            ]

    def confirm_match(self, match_id: str, *, org_id: str) -> Match:
        with self._lock:
            mid = _parse_uuid(match_id)
            match = self._matches.get(mid) if mid else None
            # Only the offering dealer may confirm; to anyone else the match
            # doesn't exist, so its existence doesn't leak.
            if match is None or str(self._offers[match.offer_id].org_id) != str(org_id):
                raise _not_found("match")
            match = confirmed(match)
            self._matches[match.id] = match
            requester = self._requirements[match.requirement_id].org_id
            self._record("match", match, "update", org_id=str(requester))
            return match

    # -- sync ---------------------------------------------------------------

    def get_changes(self, *, since: str | None, org_id: str, limit: int) -> ChangesPage:
        """Cursor-paginated, append-only. `since` omitted = full snapshot from
        the start of the log. The caller only sees public events (offers) and
        events for its own org. The cursor is opaque to clients; here it is
        the log sequence number."""
        after = parse_cursor(since)
        limit = max(1, min(limit, 500))

        with self._lock:
            visible = [
                event
                for seq, owner, event in self._log
                if seq > after and (owner is None or owner == str(org_id))
            ]
        page = visible[:limit]
        next_cursor = page[-1].cursor if page else str(after)
        return ChangesPage(changes=page, next_cursor=next_cursor, has_more=len(visible) > limit)


def same_content(a: MaterialRequirement, b: MaterialRequirement) -> bool:
    ignore = {"created_at", "updated_at"}
    return a.model_dump(exclude=ignore) == b.model_dump(exclude=ignore)


@lru_cache
def get_repository() -> Repository:
    settings = get_settings()
    if settings.data_backend == "supabase":
        from app.supabase_repository import SupabaseRepository

        return SupabaseRepository(settings.supabase_db_url)
    return MockRepository()
