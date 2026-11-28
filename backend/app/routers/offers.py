from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import Principal, require_role
from app.contract_store import load_region
from app.matching.scoring import match_offer
from app.repository import get_repository
from app.schemas import MatchListResponse, Offer, OfferListResponse
from app.validation import clean_offer, offer_problems, split_problem

router = APIRouter()

Dealer = Annotated[Principal, Depends(require_role("dealer"))]


@router.get("/offers", response_model=OfferListResponse)
def list_my_offers(principal: Dealer) -> OfferListResponse:
    return OfferListResponse(offers=get_repository().list_org_offers(org_id=principal.org_id))


@router.get("/offers/{offer_id}/matches", response_model=MatchListResponse)
def list_offer_matches(offer_id: str, principal: Dealer, limit: int = 20) -> MatchListResponse:
    """Reverse matching (B2, decision D14): the open requirements this offer
    could serve, best first. A web addition, outside the Team A contract.

    Each match carries the requirement id, how much of it this offer would
    cover, distance, delivery estimate and reasons, but not the other org's
    requirement itself. Ids are the ones the charity side sees, so a later
    reservation lands on the same match. Someone else's offer is 404.
    """
    repo = get_repository()
    offer = repo.get_org_offer(offer_id, org_id=principal.org_id)
    region = load_region(offer.country_code)
    # Only same-category requests in reach: the matcher's hard constraints
    # would drop the rest, so the database filters them on its indexes.
    nearby = repo.open_requirements(
        country_code=offer.country_code,
        category=offer.item_spec.category,
        near=offer.pickup_location,
        radius_m=region.match_radius_m,
    )
    matches = match_offer(
        offer,
        nearby,
        region,
        max(1, min(limit, 100)),
    )
    return MatchListResponse(matches=matches)


@router.post("/offers", response_model=Offer, status_code=status.HTTP_201_CREATED)
def create_offer(offer: Offer, principal: Dealer) -> Offer:
    offer = clean_offer(offer)
    _check_against_taxonomy(offer)
    return get_repository().create_offer(offer, org_id=principal.org_id)


def _check_against_taxonomy(offer: Offer) -> None:
    """A listing the matcher can't place is a listing nobody will ever see.

    Full B2 validation (app.validation): category, unit, attribute keys,
    types, enum values and required attributes. The 422 `detail` is plain
    text (the web app shows it as is), one problem per "code: detail" part.
    """
    problems = offer_problems(offer)
    if problems:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="; ".join(f"{p['code']}: {p['detail']}" for p in map(split_problem, problems)),
        )
