"""Internal event bus, PostgreSQL transactional outbox, and LISTEN/NOTIFY relay worker."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import psycopg
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, Index, Integer, String, Text, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from core.config import Settings, get_settings
from core.database.postgres import Base, PostgresManager, UUID7PrimaryKeyMixin, notify_channel

logger = logging.getLogger(__name__)

EventHandler = Callable[["DomainEvent"], Awaitable[None]]
_CHANNEL_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


class DomainEvent(BaseModel):
    """Envelope shared across the in-process event bus and outbox relay."""

    event_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    event_type: str
    aggregate_type: str
    aggregate_id: uuid.UUID
    tenant_id: uuid.UUID | None = None
    schema_version: int = 1
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    payload: dict[str, Any] = Field(default_factory=dict)


class OutboxEvent(UUID7PrimaryKeyMixin, Base):
    """Transactional outbox table written atomically with domain mutations."""

    __tablename__ = "core_outbox_events"
    __table_args__ = (Index("ix_core_outbox_events_unpublished", "published_at", "occurred_at"),)

    event_type: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    aggregate_type: Mapped[str] = mapped_column(String(80), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    schema_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_domain_event(self) -> DomainEvent:
        """Convert this ORM row into a typed `DomainEvent` envelope."""
        return DomainEvent(
            event_id=self.id,
            event_type=self.event_type,
            aggregate_type=self.aggregate_type,
            aggregate_id=self.aggregate_id,
            tenant_id=self.tenant_id,
            schema_version=self.schema_version,
            occurred_at=self.occurred_at,
            payload=dict(self.payload),
        )


async def enqueue_event(
    session: AsyncSession,
    event: DomainEvent,
    *,
    notify: bool = True,
    channel: str | None = None,
) -> OutboxEvent:
    """Persist an outbox event inside the caller's active PostgreSQL transaction.

    Optionally emits a PostgreSQL `NOTIFY` signal that fires on commit so the
    relay worker wakes immediately without waiting for the polling interval.
    """
    row = OutboxEvent(
        id=event.event_id,
        event_type=event.event_type,
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id,
        tenant_id=event.tenant_id,
        schema_version=event.schema_version,
        payload=event.payload,
        occurred_at=event.occurred_at,
    )
    session.add(row)
    await session.flush()

    if notify:
        target_channel = channel or get_settings().outbox_notify_channel
        await notify_channel(session, target_channel, str(event.event_id))

    return row


class EventBus:
    """Lightweight async in-process pub/sub dispatcher for domain events."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        """Register an async handler for an exact event type or `*` wildcard."""
        if handler not in self._subscribers[event_type]:
            self._subscribers[event_type].append(handler)

    def subscriber_map(self) -> dict[str, list[str]]:
        """Return a serializable overview of registered handlers."""
        return {
            event_type: [f"{h.__module__}.{h.__qualname__}" for h in handlers]
            for event_type, handlers in sorted(self._subscribers.items())
        }

    async def publish(self, event: DomainEvent) -> int:
        """Dispatch `event` to all matching handlers; return number invoked."""
        handlers = [*self._subscribers.get(event.event_type, ()), *self._subscribers.get("*", ())]
        for handler in handlers:
            await handler(event)
        return len(handlers)


def _psycopg_dsn(sqlalchemy_dsn: str) -> str:
    """Strip SQLAlchemy's `+psycopg` driver tag for direct `psycopg.AsyncConnection`."""
    return sqlalchemy_dsn.replace("postgresql+psycopg://", "postgresql://", 1)


class OutboxRelayWorker:
    """Background worker relaying PostgreSQL outbox rows to the in-process EventBus.

    Uses PostgreSQL `LISTEN`/`NOTIFY` for low-latency wake-ups with a bounded
    polling timeout fallback so events are delivered even if a signal is missed.
    """

    def __init__(
        self,
        pg_manager: PostgresManager,
        event_bus: EventBus,
        settings: Settings | None = None,
    ) -> None:
        self._pg = pg_manager
        self._bus = event_bus
        self._settings = settings or get_settings()
        if not _CHANNEL_NAME_RE.match(self._settings.outbox_notify_channel):
            raise ValueError(
                f"Invalid PostgreSQL NOTIFY channel name: '{self._settings.outbox_notify_channel}'"
            )
        self._wakeup = asyncio.Event()
        self._stop = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self.is_running = False
        self.processed_count = 0
        self.failed_count = 0

    async def process_once(self, *, batch_size: int | None = None) -> tuple[int, int]:
        """Claim and dispatch a batch of unpublished outbox events.

        Returns `(published_count, failed_count)` for this batch.
        """
        limit = batch_size or self._settings.outbox_batch_size
        published = 0
        failed = 0

        async with self._pg.session() as session, session.begin():
            stmt = (
                select(OutboxEvent)
                .where(
                    OutboxEvent.published_at.is_(None),
                    OutboxEvent.attempts < self._settings.outbox_max_attempts,
                )
                .order_by(OutboxEvent.occurred_at.asc(), OutboxEvent.id.asc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            rows = list((await session.execute(stmt)).scalars().all())
            for row in rows:
                row.attempts += 1
                try:
                    await self._bus.publish(row.to_domain_event())
                except Exception as exc:
                    failed += 1
                    row.last_error = f"{type(exc).__name__}: {exc}"
                    logger.exception("Failed relaying outbox event %s (%s)", row.id, row.event_type)
                else:
                    published += 1
                    row.published_at = datetime.now(UTC)
                    row.last_error = None

        self.processed_count += published
        self.failed_count += failed
        return published, failed

    async def _listen_loop(self) -> None:
        dsn = _psycopg_dsn(self._settings.postgres_dsn)
        channel = self._settings.outbox_notify_channel
        while not self._stop.is_set():
            try:
                async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
                    await conn.execute(f"LISTEN {channel}")
                    logger.info("Outbox listener attached to PostgreSQL channel '%s'", channel)
                    async for _notify in conn.notifies(
                        timeout=self._settings.outbox_poll_interval_seconds
                    ):
                        self._wakeup.set()
                        if self._stop.is_set():
                            break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Outbox LISTEN loop error (%s); retrying shortly", exc)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._stop.wait(),
                        timeout=min(self._settings.outbox_poll_interval_seconds, 5.0),
                    )

    async def _relay_loop(self) -> None:
        while not self._stop.is_set():
            self._wakeup.clear()
            try:
                published, _failed = await self.process_once()
                if published >= self._settings.outbox_batch_size:
                    continue  # Drain remaining backlog immediately
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unexpected error during outbox relay batch")

            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self._wakeup.wait(),
                    timeout=self._settings.outbox_poll_interval_seconds,
                )

    async def start(self) -> None:
        """Start the background relay and LISTEN tasks."""
        if self.is_running:
            return
        self._stop.clear()
        self.is_running = True
        self._tasks = [
            asyncio.create_task(self._relay_loop(), name="coreloom-outbox-relay"),
            asyncio.create_task(self._listen_loop(), name="coreloom-outbox-listen"),
        ]

    async def stop(self) -> None:
        """Signal shutdown and await background tasks cleanly."""
        if not self.is_running:
            return
        self._stop.set()
        self._wakeup.set()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self.is_running = False
