"""Public Pydantic v2 schemas and contracts for the purchasing module."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

PurchaseOrderStatus = Literal["draft", "received", "billed", "paid", "cancelled"]
ItemType = Literal["product", "service"]


class PurchaseOrderLineInput(BaseModel):
    item_id: uuid.UUID
    sku: str = Field(min_length=1, max_length=64)
    item_name: str = Field(min_length=1, max_length=180)
    item_type: ItemType = "product"
    quantity: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    unit_cost: Decimal = Field(ge=Decimal("0.00"), decimal_places=2)

    @field_validator("sku", mode="before")
    @classmethod
    def upper_sku(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("item_name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @property
    def line_total(self) -> Decimal:
        return (self.quantity * self.unit_cost).quantize(Decimal("0.01"))


class PurchaseOrderCreate(BaseModel):
    po_number: str = Field(min_length=1, max_length=64)
    vendor_id: uuid.UUID
    vendor_code: str = Field(min_length=1, max_length=64)
    vendor_name: str = Field(min_length=1, max_length=180)
    order_date: date = Field(default_factory=date.today)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    notes: str = Field(default="", max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)
    lines: list[PurchaseOrderLineInput] = Field(min_length=1)

    @field_validator("po_number", "vendor_code", "currency", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("vendor_name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class PurchaseOrderLineRead(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    sku: str
    item_name: str
    item_type: ItemType
    quantity: Decimal
    unit_cost: Decimal
    line_total: Decimal


class PurchaseOrderRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    po_number: str
    vendor_id: uuid.UUID
    vendor_code: str
    vendor_name: str
    order_date: date
    currency: str
    status: PurchaseOrderStatus
    total_amount: Decimal
    received_at: datetime | None
    billed_at: datetime | None
    paid_at: datetime | None = None
    notes: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    lines: list[PurchaseOrderLineRead] = Field(default_factory=list)
    created_at: datetime


class PurchaseItemOption(BaseModel):
    item_id: uuid.UUID
    sku: str
    name: str
    item_type: str
    base_price: str
    currency: str
    synced_at: datetime


class PurchaseVendorOption(BaseModel):
    partner_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    synced_at: datetime
