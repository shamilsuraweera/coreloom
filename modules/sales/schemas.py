"""Public Pydantic v2 schemas and contracts for the sales module."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

OrderStatus = Literal["draft", "invoiced", "paid", "cancelled"]
ItemType = Literal["product", "service"]


class OrderLineInput(BaseModel):
    item_id: uuid.UUID
    sku: str = Field(min_length=1, max_length=64)
    item_name: str = Field(min_length=1, max_length=180)
    item_type: ItemType = "product"
    quantity: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    unit_price: Decimal = Field(ge=Decimal("0.00"), decimal_places=2)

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
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))


class OrderCreate(BaseModel):
    order_number: str = Field(min_length=1, max_length=64)
    customer_id: uuid.UUID
    customer_code: str = Field(min_length=1, max_length=64)
    customer_name: str = Field(min_length=1, max_length=180)
    order_date: date = Field(default_factory=date.today)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    notes: str = Field(default="", max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)
    lines: list[OrderLineInput] = Field(min_length=1)

    @field_validator("order_number", "customer_code", "currency", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("customer_name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class OrderLineRead(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    sku: str
    item_name: str
    item_type: ItemType
    quantity: Decimal
    unit_price: Decimal
    line_total: Decimal


class OrderRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    order_number: str
    customer_id: uuid.UUID
    customer_code: str
    customer_name: str
    order_date: date
    currency: str
    status: OrderStatus
    total_amount: Decimal
    invoiced_at: datetime | None
    paid_at: datetime | None = None
    notes: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    lines: list[OrderLineRead] = Field(default_factory=list)
    created_at: datetime


class SalesItemOption(BaseModel):
    item_id: uuid.UUID
    sku: str
    name: str
    item_type: str
    base_price: str
    currency: str
    synced_at: datetime


class SalesCustomerOption(BaseModel):
    partner_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    synced_at: datetime
