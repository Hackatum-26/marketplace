from fastapi import APIRouter

from app.auth import CurrentPrincipal
from app.repository import get_repository
from app.schemas import (
    MatchListResponse,
    RequirementListResponse,
    RequirementsBatchRequest,
    RequirementsBatchResponse,
)

router = APIRouter()


@router.get("/requirements", response_model=RequirementListResponse)
def list_requirements(principal: CurrentPrincipal) -> RequirementListResponse:
    """The caller's own requirements, for the charity page."""
    repo = get_repository()
    return RequirementListResponse(requirements=repo.list_requirements(org_id=principal.org_id))


@router.post("/requirements:batch", response_model=RequirementsBatchResponse)
def batch_upsert_requirements(
    body: RequirementsBatchRequest,
    principal: CurrentPrincipal,
) -> RequirementsBatchResponse:
    repo = get_repository()
    results = repo.upsert_requirements(body.requirements, org_id=principal.org_id)
    return RequirementsBatchResponse(results=results)


@router.get("/requirements/{requirement_id}/matches", response_model=MatchListResponse)
def list_matches(
    requirement_id: str,
    principal: CurrentPrincipal,
    limit: int = 20,
) -> MatchListResponse:
    repo = get_repository()
    matches = repo.list_matches(requirement_id, org_id=principal.org_id, limit=limit)
    return MatchListResponse(matches=matches)


@router.get(
    "/requirements/{requirement_id}/reservations",
    response_model=MatchListResponse,
)
def list_requirement_reservations(
    requirement_id: str, principal: CurrentPrincipal
) -> MatchListResponse:
    """What has been reserved for one of the caller's requirements, and from
    whom, for the charity page. Someone else's requirement is 404."""
    repo = get_repository()
    matches = repo.list_requirement_reservations(requirement_id, org_id=principal.org_id)
    return MatchListResponse(matches=matches)
