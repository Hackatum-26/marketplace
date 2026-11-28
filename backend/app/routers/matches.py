from fastapi import APIRouter

from app.auth import CurrentPrincipal
from app.repository import get_repository
from app.schemas import Match, ReserveRequest

router = APIRouter()


@router.post("/matches/{match_id}/reserve", response_model=Match)
def reserve_match(
    match_id: str,
    body: ReserveRequest,
    principal: CurrentPrincipal,
) -> Match:
    repo = get_repository()
    return repo.reserve_match(match_id, body.quantity, org_id=principal.org_id)
