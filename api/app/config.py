import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_CONTRACT = Path(__file__).resolve().parents[2] / "contract"

# Set CONTRACT_DIR in the container, where contract/ is mounted outside the
# app tree rather than one level above it.
CONTRACT_DIR = Path(os.environ.get("CONTRACT_DIR") or _REPO_CONTRACT)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    mock_mode: bool = True

    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_secret: str = ""

    anthropic_api_key: str = ""

    cors_origins: str = "http://localhost:3000,http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
