"""Data access behind one Protocol so Team A can integrate before Supabase is live.

MOCK_MODE=true serves contract/fixtures/; MOCK_MODE=false goes to Supabase.
Both must satisfy the same Protocol, so swapping one for the other is a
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
from app.matching.scoring import match_requirement, offer_remaining, requirement_outstanding
from app.normalise import convert_quantity
from app.schemas import (
    ApiError,
    BatchItemResult,
    ChangeEvent,
    ChangesPage,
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

    def list_offers(self, *, country_code: str) -> list[Offer]: ...


def _not_implemented(what: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=f"{what} is not implemented yet",
    )


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(str(value))
    except ValueError:
        return None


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
                    results.append(
                        BatchItemResult(
                            id=req.id,
                            status="rejected",
                            error=ApiError(
                                code="org_mismatch",
                                message="requirement org_id does not match the caller's org",
                                i18n_key="error.org_mismatch",
                            ),
                        )
                    )
                    continue

                existing = self._requirements.get(req.id)
                if existing is None:
                    stored = req.model_copy(update={"created_at": now, "updated_at": now})
                    self._requirements[req.id] = stored
                    self._record("requirement", stored, "create", org_id=str(org_id))
                    results.append(BatchItemResult(id=req.id, status="created"))
                elif _same_content(existing, req):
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

    def list_offers(self, *, country_code: str) -> list[Offer]:
        code = country_code.upper()
        return [o for o in self._offers.values() if o.country_code == code]

    # -- matches ------------------------------------------------------------

    def list_matches(self, requirement_id: str, *, org_id: str, limit: int) -> list[Match]:
        with self._lock:
            req = self._owned_requirement(requirement_id, org_id)
            region = load_region(req.country_code)
            proposals = match_requirement(
                req,
                self.list_offers(country_code=req.country_code),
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
            if match.status != MatchStatus.PROPOSED:
                raise _conflict(f"match is already {match.status}")

            offer = self._offers[match.offer_id]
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

            now = self._clock()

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
            self._offers[offer.id] = offer
            self._record("offer", offer, "update", org_id=None)

            # Requirement: a reservation counts toward fulfilment in the mock.
            fulfilled_before = (
                convert_quantity(req.quantity_fulfilled, req_unit).value
                if req.quantity_fulfilled
                else 0.0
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
            self._requirements[req.id] = req
            self._record("requirement", req, "update", org_id=str(req.org_id))

            match = match.model_copy(
                update={
                    "status": MatchStatus.RESERVED,
                    "quantity_matched": Quantity(value=wanted, unit=req_unit),
                    "offer": offer,
                }
            )
            self._matches[match.id] = match
            self._record("match", match, "update", org_id=str(req.org_id))
            return match

    # -- sync ---------------------------------------------------------------

    def get_changes(self, *, since: str | None, org_id: str, limit: int) -> ChangesPage:
        """Cursor-paginated, append-only. `since` omitted = full snapshot from
        the start of the log. The caller only sees public events (offers) and
        events for its own org. The cursor is opaque to clients; here it is
        the log sequence number."""
        if since in (None, ""):
            after = 0
        else:
            try:
                after = int(since)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail="invalid cursor"
                ) from exc
            if after < 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail="invalid cursor"
                )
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


def _same_content(a: MaterialRequirement, b: MaterialRequirement) -> bool:
    ignore = {"created_at", "updated_at"}
    return a.model_dump(exclude=ignore) == b.model_dump(exclude=ignore)


class SupabaseRepository:
    """Real implementation. Owned by B1.

    Pass the caller's JWT, not the service-role key, on any path that reads
    tenant rows — row-level security is the tenant boundary and the
    service-role key bypasses it entirely.
    """

    def upsert_requirements(
        self, requirements: list[MaterialRequirement], *, org_id: str
    ) -> list[BatchItemResult]:
        raise _not_implemented("supabase upsert_requirements")

    def list_matches(self, requirement_id: str, *, org_id: str, limit: int) -> list[Match]:
        raise _not_implemented("supabase list_matches")

    def reserve_match(self, match_id: str, quantity: Quantity, *, org_id: str) -> Match:
        raise _not_implemented("supabase reserve_match")

    def get_changes(self, *, since: str | None, org_id: str, limit: int) -> ChangesPage:
        raise _not_implemented("supabase get_changes")

    def list_offers(self, *, country_code: str) -> list[Offer]:
        raise _not_implemented("supabase list_offers")


@lru_cache
def get_repository() -> Repository:
    return MockRepository() if get_settings().mock_mode else SupabaseRepository()
