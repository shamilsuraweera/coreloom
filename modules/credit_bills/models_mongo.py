"""Beanie / MongoDB documents owned exclusively by the credit_bills module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class CreditBillDetailsDocument(UUID7Document):
    """Flexible notes, attachment refs, tags, and itemized breakdown in MongoDB."""

    credit_bill_id: uuid.UUID
    tenant_id: uuid.UUID
    notes: str = ""
    attachment_ref: str = ""
    tags: list[str] = Field(default_factory=list)
    line_breakdown: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "cb_bill_details"
        indexes: tuple[str, ...] = ("credit_bill_id", "tenant_id")


class CreditBillPartnerProjectionDocument(UUID7Document):
    """Event-synced partner projection (customers & vendors) from master_data."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "cb_partner_projections"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id", "code")


class CreditBillSourceProjectionDocument(UUID7Document):
    """Event-synced source documents (PO bills, sales invoices, approved expenses)."""

    source_type: str  # "sales_invoice" | "purchase_bill" | "expense"
    source_id: uuid.UUID
    doc_number: str
    tenant_id: uuid.UUID
    partner_code: str = ""
    partner_name: str = ""
    total_amount: str
    currency: str = "USD"
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "cb_source_projections"
        indexes: tuple[str, ...] = ("source_id", "tenant_id", "doc_number")
