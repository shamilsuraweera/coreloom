"""Async PostgreSQL 19 connection manager, declarative base, and UUIDv7 mixins."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import DateTime, MetaData, func, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from core.config import Settings, get_settings

# Deterministic constraint naming convention for Alembic migrations
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Shared declarative base for Coreloom PostgreSQL models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UUID7PrimaryKeyMixin:
    """Primary key mixin using Python 3.14 native time-sortable UUIDv7."""

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid7,
    )


class TimestampMixin:
    """UTC creation and modification timestamp columns."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        server_default=func.now(),
        nullable=False,
    )


class PostgresManager:
    """Manages the async SQLAlchemy 2.x engine and session pool for PostgreSQL."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._engine: AsyncEngine | None = None
        self._sessionmaker: async_sessionmaker[AsyncSession] | None = None

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            raise RuntimeError("PostgresManager is not initialized. Call init() first.")
        return self._engine

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        if self._sessionmaker is None:
            raise RuntimeError("PostgresManager is not initialized. Call init() first.")
        return self._sessionmaker

    def init(self) -> None:
        """Create the async engine and session factory if not already initialized."""
        if self._engine is not None:
            return
        self._engine = create_async_engine(
            self._settings.postgres_dsn,
            echo=self._settings.postgres_echo,
            pool_size=self._settings.postgres_pool_size,
            max_overflow=self._settings.postgres_max_overflow,
            pool_pre_ping=True,
        )
        self._sessionmaker = async_sessionmaker(
            bind=self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    async def close(self) -> None:
        """Dispose of the connection pool."""
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._sessionmaker = None

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield an async SQLAlchemy session."""
        async with self.sessionmaker() as db_session:
            yield db_session

    async def ping(self) -> str:
        """Verify PostgreSQL connectivity and return the server version string."""
        async with self.engine.connect() as conn:
            result = await conn.execute(text("SELECT version()"))
            version = result.scalar_one()
        return str(version)


async def notify_channel(session: AsyncSession, channel: str, payload: str = "") -> None:
    """Send a PostgreSQL NOTIFY signal within the current transaction."""
    await session.execute(
        text("SELECT pg_notify(:channel, :payload)"),
        {"channel": channel, "payload": payload},
    )


@lru_cache(maxsize=1)
def get_postgres_manager() -> PostgresManager:
    """Return the process-wide PostgresManager singleton."""
    return PostgresManager()
