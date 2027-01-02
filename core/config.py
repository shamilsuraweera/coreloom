"""Application configuration loaded from environment variables and `.env`."""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import quote_plus

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings for Coreloom."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "Coreloom"
    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 8080
    secret_key: str = "change-me-to-a-long-random-secret-value"
    enabled_modules: list[str] = Field(
        default_factory=lambda: [
            "master_data",
            "accounting",
            "sales",
            "crm",
            "inventory",
            "expenses",
            "purchasing",
            "credit_bills",
            "vendor_bills",
            "reporting",
            "customer_invoices",
            "banking",
        ]
    )

    # PostgreSQL 19 (SQLAlchemy 2.x async + psycopg)
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "coreloom"
    postgres_user: str = "coreloom"
    postgres_password: str = "coreloom_dev_password"
    postgres_pool_size: int = 10
    postgres_max_overflow: int = 20
    postgres_echo: bool = False
    database_url: str | None = None

    # MongoDB 9 (PyMongo Async / Beanie)
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db: str = "coreloom"
    mongo_max_pool_size: int = 50
    mongo_min_pool_size: int = 5

    # Outbox / Events
    outbox_poll_interval_seconds: float = 2.0
    outbox_batch_size: int = 100
    outbox_notify_channel: str = "coreloom_outbox"
    outbox_max_attempts: int = 5
    outbox_worker_enabled: bool = True

    # Audit
    audit_max_snapshot_bytes: int = 16_384

    # Optional bootstrap admin for `uv run python -m core.seed`
    default_tenant_name: str = "Default Company"
    default_tenant_slug: str = "default"
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None
    bootstrap_admin_name: str = "Administrator"
    session_max_age_seconds: int = 60 * 60 * 24  # 24 hours

    @computed_field  # type: ignore[prop-decorator]
    @property
    def postgres_dsn(self) -> str:
        """Async SQLAlchemy DSN using psycopg 3."""
        if self.database_url:
            return self.database_url
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password)
        return (
            f"postgresql+psycopg://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
