"""Beanie / MongoDB documents owned exclusively by the sales module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class SalesItemProjectionDocument(UUID7Document):
    """Event-synced catalog item projection populated from master_data events."""

    item_id: uuid.UUID
    tenant_id: uuid.UUID
    sku: str
    name: str
    item_type: str
    base_price: str
    currency: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "sales_item_projections"
        indexes: tuple[str, ...] = ("item_id", "tenant_id", "sku")


class SalesCustomerProjectionDocument(UUID7Document):
    """Event-synced customer projection populated from master_data partner events."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "sales_customer_projections"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id", "code")


class SalesOrderDetailsDocument(UUID7Document):
    """Flexible order notes, shipping fields, and custom metadata stored in MongoDB."""

    order_id: uuid.UUID
    tenant_id: uuid.UUID
    notes: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "sales_order_details"
        indexes: tuple[str, ...] = ("order_id", "tenant_id")


class SalesWonDealDocument(UUID7Document):
    """Event-synced won CRM deals ready to convert into sales orders."""

    lead_id: uuid.UUID
    tenant_id: uuid.UUID
    lead_number: str
    company_name: str
    contact_name: str
    expected_value: str
    currency: str = "USD"
    partner_code: str | None = None
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "sales_won_deals"
        indexes: tuple[str, ...] = ("lead_id", "tenant_id", "lead_number")
