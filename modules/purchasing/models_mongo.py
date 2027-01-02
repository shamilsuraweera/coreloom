"""Beanie / MongoDB documents owned exclusively by the purchasing module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class PurchaseItemProjectionDocument(UUID7Document):
    """Event-synced item projection populated from master_data events."""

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
        name = "po_item_projections"
        indexes: tuple[str, ...] = ("item_id", "tenant_id", "sku")


class PurchaseVendorProjectionDocument(UUID7Document):
    """Event-synced vendor projection populated from master_data partner events."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "po_vendor_projections"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id", "code")


class PurchaseOrderDetailsDocument(UUID7Document):
    """Flexible PO notes, supplier references, and custom metadata in MongoDB."""

    order_id: uuid.UUID
    tenant_id: uuid.UUID
    notes: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "po_order_details"
        indexes: tuple[str, ...] = ("order_id", "tenant_id")


class PurchaseReorderAlertDocument(UUID7Document):
    """Low-stock reorder alerts synced from inventory events."""

    item_id: uuid.UUID
    tenant_id: uuid.UUID
    sku: str
    name: str
    on_hand: str
    reorder_level: str
    resolved: bool = False
    source_event_id: uuid.UUID
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "po_reorder_alerts"
        indexes: tuple[str, ...] = ("item_id", "tenant_id", "resolved")
