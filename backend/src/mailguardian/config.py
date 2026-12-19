"""Application settings loaded from environment variables / a ``.env`` file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the MailGuardian backend.

    Values can be set via environment variables prefixed with ``MG_``
    (e.g. ``MG_DATABASE_URL``) or a ``.env`` file next to the backend.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="MG_",
        extra="ignore",
    )

    app_name: str = "MailGuardian"
    environment: str = "development"
    debug: bool = True

    # SQLAlchemy URL. The app uses the async psycopg driver; Alembic uses
    # the same URL synchronously.
    database_url: str = (
        "postgresql+psycopg://mailguardian:mailguardian@localhost:5432/mailguardian"
    )

    api_v1_prefix: str = "/api/v1"
    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    # Sessions
    session_ttl_minutes: int = 60 * 24 * 7  # 7 days

    # TOTP
    totp_issuer: str = "MailGuardian"

    # Passkeys (WebAuthn) relying party
    rp_id: str = "localhost"
    rp_origin: str = "http://localhost:3000"

    # Scheduler
    scheduler_enabled: bool = True
    scheduler_tick_seconds: int = 30


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings instance for the process."""
    return Settings()
