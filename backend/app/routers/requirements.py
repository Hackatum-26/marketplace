from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from app.auth import CurrentPrincipal
from app.contract_store import load_region
from app.matching.allocation import Plan, allocate, plan_matches
from app.repository import get_repository
from app.schemas import (
    BatchItemResult,
    Match,
    MatchListResponse,
    Quantity,
    RequirementListResponse,
    RequirementsBatchRequest,
    RequirementsBatchResponse,
)
from app.validation import clean_requirement, invalid_item_error, requirement_problems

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
    """Each requirement is cleaned and validated against the taxonomy first
    (app.validation). An invalid one comes back `rejected` with
    `invalid_item_spec` and its problems; the valid ones are stored as before,
    and results keep the request order."""
    repo = get_repository()
    cleaned = [clean_requirement(r) for r in body.requirements]
    problems = [requirement_problems(r) for r in cleaned]
    valid = [r for r, p in zip(cleaned, problems, strict=True) if not p]
    stored = iter(repo.upsert_requirements(valid, org_id=principal.org_id) if valid else [])
    results = [
        BatchItemResult(id=r.id, status="rejected", error=invalid_item_error(p))
        if p
        else next(stored)
        for r, p in zip(cleaned, problems, strict=True)
    ]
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


class PlanResponse(BaseModel):
    """Matcher v2 plan for one requirement (decision D15). A web addition,
    outside the Team A contract."""

    requirement_id: UUID
    # One or more offers that together cover the need; quantity_matched is
    # the planned share, already split fairly with other open requirements.
    matches: list[Match]
    quantity_covered: Quantity
    quantity_outstanding: Quantity
    complete: bool


@router.get("/requirements/{requirement_id}/plan", response_model=PlanResponse)
def get_plan(requirement_id: str, principal: CurrentPrincipal) -> PlanResponse:
    """Combined, fair plan: offers split across every open requirement in the
    country by priority-weighted max-min fairness, then combined per
    requirement until its need is covered. Each match is reservable with
    POST /v1/matches/{id}/reserve for its planned quantity."""
    repo = get_repository()
    req = repo.get_requirement(requirement_id, org_id=principal.org_id)
    # Stores the v1 proposals, so every match in the plan can be reserved.
    repo.list_matches(requirement_id, org_id=principal.org_id, limit=100)

    # Category is a hard constraint, so requirements and offers of other
    # categories never touch this plan: leaving them out changes nothing but
    # the work. No radius cut: competitors reach offers this one cannot, and
    # that shapes how much of a shared offer is left for it.
    category = req.item_spec.category
    competing = repo.open_requirements(country_code=req.country_code, category=category)
    if req.id not in {r.id for r in competing}:
        competing.append(req)
    plans = allocate(
        competing,
        repo.list_offers(country_code=req.country_code, category=category),
        {req.country_code: load_region(req.country_code)},
        exclude=repo.reserved_pairs(country_code=req.country_code),
    )
    plan = plans.get(req.id) or Plan(req)
    unit = req.quantity_required.unit
    return PlanResponse(
        requirement_id=req.id,
        matches=plan_matches(plan),
        quantity_covered=Quantity(value=round(plan.covered, 3), unit=unit),
        quantity_outstanding=Quantity(value=round(plan.outstanding, 3), unit=unit),
        complete=plan.complete,
    )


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
