from fastapi import APIRouter

from app.auth import CurrentPrincipal
from app.repository import get_repository
from app.schemas import ChangesPage

router = APIRouter()


@router.get("/changes", response_model=ChangesPage)
def get_changes(
    principal: CurrentPrincipal,
    since: str | None = None,
    limit: int = 100,
) -> ChangesPage:
    repo = get_repository()
    return repo.get_changes(since=since, org_id=principal.org_id, limit=limit)
