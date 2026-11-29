import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_contract_dir() -> Path:
    """Locate contract/ across local, container, and serverless layouts.

    CONTRACT_DIR wins when set (the container mounts it outside the app tree).
    Otherwise walk up from this file: the repo has it two levels up, but a
    serverless bundle may root it elsewhere, so searching beats hardcoding.
    """
    if env_dir := os.environ.get("CONTRACT_DIR"):
        return Path(env_dir)

    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "contract"
        if (candidate / "regions").is_dir():
            return candidate

    # Nothing found — return the repo-relative path so the error names a
    # real location rather than a cwd-dependent one.
    return here.parents[2] / "contract"


CONTRACT_DIR = _find_contract_dir()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Allow requests without a token, acting as the demo charity
    # (auth.MOCK_PRINCIPAL). Tokens are verified whenever present either way.
    mock_mode: bool = True
    # Where data lives, independent of auth: "mock" keeps fixtures in process
    # memory, which does not survive across serverless instances; "supabase"
    # persists in Postgres via supabase_db_url.
    data_backend: Literal["mock", "supabase"] = "mock"
    # Postgres connection string. On Vercel use the transaction pooler URL
    # (port 6543) from the dashboard's Connect panel.
    supabase_db_url: str = ""

    supabase_url: str = ""
    # New Supabase key names: publishable (client-safe, replaces anon) and
    # secret (server-only, replaces service_role). Both still start with
    # "sb_" rather than being a JWT.
    supabase_publishable_key: str = ""
    supabase_secret_key: str = ""

    # New projects sign user JWTs with ES256 via rotatable signing keys, not
    # the legacy shared "JWT secret" (HS256-only, Settings > API > JWT
    # settings is now a deprecated page). Verify against the public JWKS
    # instead. Override only for a legacy HS256 project; otherwise this is
    # derived from supabase_url and nothing extra needs setting.
    supabase_jwks_url: str = ""
    supabase_jwt_issuer: str = ""

    anthropic_api_key: str = ""

    # Road distances for the matcher (B2, decision D11). With a key the
    # matcher uses OpenRouteService road distance and drive time; without one
    # (or if ORS fails) it uses straight-line distance. Free key:
    # https://openrouteservice.org/dev/#/signup
    ors_api_key: str = ""
    ors_profile: str = "driving-car"  # or driving-hgv for trucks
    ors_timeout_s: float = 5.0

    # Live diesel price for pickup estimates (app/matching/fuel.py). The whole
    # Authorization value CollectAPI issues, "apikey <token>". Blank = the
    # static price in contract/delivery/{CC}.json.
    collectapi_key: str = ""

    cors_origins: str = "http://localhost:3000,http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def resolved_jwks_url(self) -> str:
        if self.supabase_jwks_url:
            return self.supabase_jwks_url
        return f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"

    @property
    def resolved_jwt_issuer(self) -> str:
        if self.supabase_jwt_issuer:
            return self.supabase_jwt_issuer
        return f"{self.supabase_url.rstrip('/')}/auth/v1"


@lru_cache
def get_settings() -> Settings:
    return Settings()
