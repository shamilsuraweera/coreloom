"""Beanie / MongoDB documents owned exclusively by the crm module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class CrmActivityTimelineDocument(UUID7Document):
    """Flexible, append-style activity timeline for a CRM lead."""

    lead_id: uuid.UUID
    tenant_id: uuid.UUID
    entries: list[dict[str, Any]] = Field(default_factory=list)

    class Settings:
        name = "crm_activity_timelines"
        indexes: tuple[str, ...] = ("lead_id", "tenant_id")


class CrmPartnerProjectionDocument(UUID7Document):
    """Event-synced customer projection populated from master_data partner events."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "crm_partner_projections"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id", "code")


class CrmOrderProjectionDocument(UUID7Document):
    """Event-synced closed revenue projection populated from sales.order.invoiced."""

    order_id: uuid.UUID
    tenant_id: uuid.UUID
    order_number: str
    customer_id: uuid.UUID
    customer_code: str
    customer_name: str
    total_amount: str
    currency: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "crm_order_projections"
        indexes: tuple[str, ...] = ("order_id", "tenant_id", "customer_id")
