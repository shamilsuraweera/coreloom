"""Internal event bus contracts and PostgreSQL transactional outbox model."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from core.database.postgres import Base, UUID7PrimaryKeyMixin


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
