from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import Principal, require_role
from app.contract_store import taxonomy_for_country
from app.repository import get_repository
from app.schemas import Offer, OfferListResponse

router = APIRouter()

Dealer = Annotated[Principal, Depends(require_role("dealer"))]


@router.get("/offers", response_model=OfferListResponse)
def list_my_offers(principal: Dealer) -> OfferListResponse:
    return OfferListResponse(offers=get_repository().list_org_offers(org_id=principal.org_id))


@router.post("/offers", response_model=Offer, status_code=status.HTTP_201_CREATED)
def create_offer(offer: Offer, principal: Dealer) -> Offer:
    _check_against_taxonomy(offer)
    return get_repository().create_offer(offer, org_id=principal.org_id)


def _check_against_taxonomy(offer: Offer) -> None:
    """A listing the matcher can't place is a listing nobody will ever see."""
    categories = {c.key: c for c in taxonomy_for_country(offer.country_code).categories}
    category = categories.get(offer.item_spec.category)
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"unknown category '{offer.item_spec.category}' for {offer.country_code}",
        )
    if offer.quantity_available.unit != category.unit:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{category.key} is listed in {category.unit.value}, "
            f"not {offer.quantity_available.unit.value}",
        )
