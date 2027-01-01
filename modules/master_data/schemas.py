"""Public Pydantic v2 schemas and event contracts for master_data."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ItemType = Literal["product", "service"]
PartnerType = Literal["customer", "vendor", "both"]


class ItemCreate(BaseModel):
    """Input payload for creating a catalog item with flexible MongoDB attributes."""

    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=180)
    item_type: ItemType = "product"
    unit_of_measure: str = Field(default="unit", min_length=1, max_length=32)
    base_price: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    attributes: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)

    @field_validator("sku", "currency", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("name", "unit_of_measure", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ItemRead(BaseModel):
    """Combined PostgreSQL master record + MongoDB dynamic attributes view."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    sku: str
    name: str
    item_type: ItemType
    unit_of_measure: str
    base_price: Decimal
    currency: str
    is_active: bool
    attributes: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class PartnerCreate(BaseModel):
    """Input payload for creating a customer/vendor master partner."""

    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=180)
    partner_type: PartnerType = "customer"
    email: str | None = Field(default=None, max_length=255)
    tax_id: str | None = Field(default=None, max_length=64)
    attributes: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class PartnerRead(BaseModel):
    """Combined PostgreSQL partner record + MongoDB flexible profile view."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    partner_type: PartnerType
    email: str | None
    tax_id: str | None
    is_active: bool
    attributes: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
