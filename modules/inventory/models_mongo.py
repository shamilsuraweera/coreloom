"""Beanie / MongoDB documents owned exclusively by the inventory module."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class StockItemMetaDocument(UUID7Document):
    """Flexible warehouse, bin, lot, and shelf metadata stored in MongoDB."""

    item_id: uuid.UUID
    tenant_id: uuid.UUID
    warehouse: str = "MAIN"
    bin_location: str = ""
    notes: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "inv_item_metadata"
        indexes: tuple[str, ...] = ("item_id", "tenant_id", "warehouse")
