"""Beanie / MongoDB projection documents owned exclusively by accounting."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import Field

from core.database.mongo import UUID7Document


class CatalogItemProjectionDocument(UUID7Document):
    """Event-synced read projection of master_data items for accounting mapping."""

    item_id: uuid.UUID
    tenant_id: uuid.UUID
    sku: str
    name: str
    item_type: str
    base_price: str
    currency: str
    default_account_code: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "acc_item_projections"
        indexes: tuple[str, ...] = ("item_id", "tenant_id", "sku")


class PartnerLedgerProjectionDocument(UUID7Document):
    """Event-synced read projection of master_data partners for AR/AP control mapping."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    default_control_account: str
    source_event_id: uuid.UUID
    synced_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "acc_partner_projections"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id", "code")
