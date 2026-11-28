"""Data access behind one Protocol so Team A can integrate before Supabase is live.

MOCK_MODE=true serves contract/fixtures/; MOCK_MODE=false goes to Supabase.
Both must satisfy the same Protocol, so swapping one for the other is a
config change and never an app change.
"""

from functools import lru_cache
from typing import Protocol

from fastapi import HTTPException, status

from app.config import get_settings
from app.schemas import (
    BatchItemResult,
    ChangesPage,
    Match,
    MaterialRequirement,
    Offer,
    Quantity,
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


class MockRepository:
    """Serves contract/fixtures/. Owned by B2 — wire the matcher in here."""

    def upsert_requirements(
        self, requirements: list[MaterialRequirement], *, org_id: str
    ) -> list[BatchItemResult]:
        raise _not_implemented("mock upsert_requirements")

    def list_matches(self, requirement_id: str, *, org_id: str, limit: int) -> list[Match]:
        raise _not_implemented("mock list_matches")

    def reserve_match(self, match_id: str, quantity: Quantity, *, org_id: str) -> Match:
        raise _not_implemented("mock reserve_match")

    def get_changes(self, *, since: str | None, org_id: str, limit: int) -> ChangesPage:
        raise _not_implemented("mock get_changes")

    def list_offers(self, *, country_code: str) -> list[Offer]:
        raise _not_implemented("mock list_offers")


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
