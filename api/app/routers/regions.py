from fastapi import APIRouter

from app.contract_store import load_region
from app.schemas import RegionConfig

router = APIRouter()


@router.get("/regions/{country}", response_model=RegionConfig)
def get_region(country: str) -> RegionConfig:
    return load_region(country)
