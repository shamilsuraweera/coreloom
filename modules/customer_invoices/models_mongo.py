"""Beanie / MongoDB documents owned exclusively by the customer_invoices module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class CustomerInvoiceDetailsDocument(UUID7Document):
    """Flexible notes, attachment refs, tags, line items, and credit dedup in MongoDB."""

    invoice_id: uuid.UUID
    tenant_id: uuid.UUID
    notes: str = ""
    attachment_ref: str = ""
    tags: list[str] = Field(default_factory=list)
    line_items: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    applied_credit_events: list[str] = Field(default_factory=list)

    class Settings:
        name = "ci_invoice_details"
        indexes: tuple[str, ...] = ("invoice_id", "tenant_id")


class CustomerInvoiceCustomerProjectionDocument(UUID7Document):
    """Event-synced customer projection populated from master_data partner events."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "ci_customer_projections"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id", "code")
