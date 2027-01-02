"""Beanie / MongoDB documents owned exclusively by the vendor_bills module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class VendorBillDetailsDocument(UUID7Document):
    """Flexible notes, attachment refs, tags, and itemized lines in MongoDB."""

    bill_id: uuid.UUID
    tenant_id: uuid.UUID
    notes: str = ""
    attachment_ref: str = ""
    tags: list[str] = Field(default_factory=list)
    line_items: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    applied_credit_events: list[str] = Field(default_factory=list)

    class Settings:
        name = "vb_bill_details"
        indexes: tuple[str, ...] = ("bill_id", "tenant_id")


class VendorBillVendorProjectionDocument(UUID7Document):
    """Event-synced vendor projection populated from master_data partner events."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "vb_vendor_projections"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id", "code")
