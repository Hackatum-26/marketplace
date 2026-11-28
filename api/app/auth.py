"""Bearer-token auth. org_id and role come from Supabase JWT claims only.

Never accept org_id from a request body — that would let any caller read
another tenant's rows straight past row-level security.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from jose import JWTError, jwt

from app.config import Settings, get_settings

MOCK_PRINCIPAL = None  # set below; kept here so the name is importable


@dataclass(frozen=True)
class Principal:
    user_id: str
    org_id: str
    role: str
    country_code: str | None = None


MOCK_PRINCIPAL = Principal(
    user_id="00000000-0000-0000-0000-0000000000aa",
    org_id="00000000-0000-0000-0000-00000000000b",
    role="charity",
    country_code="IN",
)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def current_principal(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    if settings.mock_mode:
        return MOCK_PRINCIPAL

    if not authorization or not authorization.lower().startswith("bearer "):
        raise _unauthorized("missing bearer token")

    token = authorization.split(" ", 1)[1]
    try:
        claims = jwt.decode(
            token,
            settings.supabase_jwt_secret,
            algorithms=["HS256"],
            audience="authenticated",
        )
    except JWTError as exc:
        raise _unauthorized("invalid token") from exc

    app_meta = claims.get("app_metadata") or {}
    org_id = app_meta.get("org_id")
    if not org_id:
        raise _unauthorized("token has no org_id claim")

    return Principal(
        user_id=claims["sub"],
        org_id=org_id,
        role=app_meta.get("role", "charity"),
        country_code=app_meta.get("country_code"),
    )


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require_role(*allowed: str):
    def _check(principal: CurrentPrincipal) -> Principal:
        if principal.role not in allowed and principal.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"role '{principal.role}' may not perform this action",
            )
        return principal

    return _check
