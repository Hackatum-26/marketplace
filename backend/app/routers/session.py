from typing import Annotated

from fastapi import APIRouter, Depends

from app.auth import CurrentPrincipal
from app.config import Settings, get_settings
from app.schemas import ClientConfig, Me

router = APIRouter()


@router.get("/me", response_model=Me)
def me(principal: CurrentPrincipal) -> Me:
    return Me(
        org_id=principal.org_id,
        role=principal.role,
        country_code=principal.country_code,
        org_name=principal.org_name,
        email=principal.email,
        anonymous=principal.anonymous,
    )


@router.get("/config", response_model=ClientConfig)
def client_config(settings: Annotated[Settings, Depends(get_settings)]) -> ClientConfig:
    # Served at runtime rather than baked into the web build, so one build
    # works against any Supabase project the server is pointed at.
    return ClientConfig(
        supabase_url=settings.supabase_url,
        supabase_publishable_key=settings.supabase_publishable_key,
    )
