from fastapi import APIRouter, Query

from app.contract_store import load_taxonomy, taxonomy_for_country
from app.schemas import Taxonomy

router = APIRouter()


@router.get("/taxonomy", response_model=Taxonomy)
def get_taxonomy(
    country: str = Query(pattern=r"^[A-Z]{2}$"),
    version: str | None = None,
) -> Taxonomy:
    if version:
        return load_taxonomy(version)
    return taxonomy_for_country(country)
