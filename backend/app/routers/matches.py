from typing import Annotated

from fastapi import APIRouter, Depends

from app.auth import CurrentPrincipal, Principal, require_role
from app.repository import get_repository
from app.schemas import Match, MatchListResponse, ReserveRequest

router = APIRouter()

Dealer = Annotated[Principal, Depends(require_role("dealer"))]


@router.post("/matches/{match_id}/reserve", response_model=Match)
def reserve_match(
    match_id: str,
    body: ReserveRequest,
    principal: CurrentPrincipal,
) -> Match:
    repo = get_repository()
    return repo.reserve_match(match_id, body.quantity, org_id=principal.org_id)


@router.get("/reservations", response_model=MatchListResponse)
def list_reservations(principal: Dealer) -> MatchListResponse:
    """Reservations charities have made on the caller's offers."""
    return MatchListResponse(matches=get_repository().list_reservations(org_id=principal.org_id))


@router.post("/matches/{match_id}/confirm", response_model=Match)
def confirm_match(match_id: str, principal: Dealer) -> Match:
    """The offering dealer accepts a reservation."""
    return get_repository().confirm_match(match_id, org_id=principal.org_id)
