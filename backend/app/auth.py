"""Bearer-token auth. org_id and role come from Supabase JWT claims only.

Never accept org_id from a request body — that would let any caller read
another tenant's rows straight past row-level security.

Hybrid while MOCK_MODE=true: a request with a token acts as that user's org;
a request with no token acts as the demo charity (MOCK_PRINCIPAL), which is
how Team A's app integrates today. A token that is present but invalid is
always rejected and never falls back to the demo org, so a broken login can't
silently turn into someone else's identity. MOCK_MODE=false requires a token.

Verifies against the project's JWKS, not a shared secret: new Supabase
projects sign user tokens with a rotatable ES256 key, and the legacy shared
"JWT secret" (HS256-only) is no longer issued for them.
"""

from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException, status
from jwt import PyJWKClient

from app.config import Settings, get_settings


@dataclass(frozen=True)
class Principal:
    user_id: str
    org_id: str
    role: str
    country_code: str | None = None
    org_name: str | None = None
    email: str | None = None
    anonymous: bool = False


MOCK_PRINCIPAL = Principal(
    user_id="00000000-0000-0000-0000-0000000000aa",
    org_id="00000000-0000-0000-0000-00000000000b",
    role="charity",
    country_code="IN",
    org_name="Demo charity",
    anonymous=True,
)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


@lru_cache
def _jwk_client(jwks_url: str) -> PyJWKClient:
    # Caches fetched keys internally and re-fetches on an unseen `kid`, so
    # one client per URL is safe to reuse across requests and a key
    # rotation doesn't need a redeploy.
    return PyJWKClient(jwks_url)


def current_principal(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    if not authorization:
        if settings.mock_mode:
            return MOCK_PRINCIPAL
        raise _unauthorized("missing bearer token")

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized("authorization header must be 'Bearer <token>'")
    if not settings.supabase_url and not settings.supabase_jwks_url:
        raise _unauthorized("token auth is not configured: set SUPABASE_URL")

    try:
        signing_key = _jwk_client(settings.resolved_jwks_url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["ES256", "RS256"],
            audience="authenticated",
            issuer=settings.resolved_jwt_issuer,
        )
    except jwt.PyJWTError as exc:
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
        org_name=app_meta.get("org_name"),
        email=claims.get("email"),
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
