"""Application settings loaded from environment variables."""

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings for the dispatch platform.

    Every field can be set with a DISPATCH_ prefixed environment
    variable, for example DISPATCH_DATABASE_URL. The database URL
    also accepts a plain DATABASE_URL, which is the name used by
    the Docker Compose service, so the same setting works in
    both places.
    """

    model_config = SettingsConfigDict(env_prefix="DISPATCH_")

    database_url: str = Field(
        default="sqlite:///./data/dispatch.db",
        validation_alias=AliasChoices("DISPATCH_DATABASE_URL", "DATABASE_URL"),
    )
    pod_dir: str = "./data/pod"
    edi_outbox_dir: str = "./data/edi"
    app_version: str = "0.1.0"
    simulated_trucks_default: int = 8000
    jwt_secret_key: str = "dev-only-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    rate_limit_per_minute: int = 60
    bcrypt_rounds: int = 12


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
