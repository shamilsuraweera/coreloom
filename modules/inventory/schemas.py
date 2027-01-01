"""Public Pydantic v2 schemas and contracts for the inventory module."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

MovementType = Literal["receipt", "adjustment", "sale_issue"]


class StockReceiveInput(BaseModel):
    quantity: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    reference: str | None = Field(default=None, max_length=120)
    notes: str = Field(default="", max_length=255)


class StockAdjustInput(BaseModel):
    quantity_delta: Decimal = Field(default=Decimal("0.00"), decimal_places=2)
    reorder_level: Decimal | None = Field(default=None, ge=Decimal("0.00"), decimal_places=2)
    warehouse: str | None = Field(default=None, max_length=64)
    bin_location: str | None = Field(default=None, max_length=64)
    reference: str | None = Field(default=None, max_length=120)
    notes: str = Field(default="", max_length=255)

    @field_validator("warehouse", "bin_location", mode="before")
    @classmethod
    def normalize_location(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or None
        return value


class StockItemRead(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    tenant_id: uuid.UUID
    sku: str
    name: str
    unit_of_measure: str
    on_hand: Decimal
    reorder_level: Decimal
    low_stock: bool
    warehouse: str = "MAIN"
    bin_location: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime


class StockMovementRead(BaseModel):
    id: uuid.UUID
    stock_item_id: uuid.UUID
    sku: str
    item_name: str
    movement_type: MovementType
    quantity_delta: Decimal
    reference: str | None
    notes: str
    occurred_at: datetime
