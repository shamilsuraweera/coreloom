"""Beanie / MongoDB documents owned exclusively by the expenses module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class ExpenseReceiptDocument(UUID7Document):
    """Flexible receipt metadata, notes, tags, and itemized line breakdowns."""

    expense_id: uuid.UUID
    tenant_id: uuid.UUID
    receipt_reference: str = ""
    receipt_filename: str = ""
    notes: str = ""
    tags: list[str] = Field(default_factory=list)
    line_breakdown: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "exp_receipt_details"
        indexes: tuple[str, ...] = ("expense_id", "tenant_id")


class ExpenseVendorProjectionDocument(UUID7Document):
    """Event-synced vendor projection populated from master_data partner events."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "exp_vendor_projections"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id", "code")
