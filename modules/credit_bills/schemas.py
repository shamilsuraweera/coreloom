"""Public Pydantic v2 schemas and contracts for the credit_bills module."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

CreditBillType = Literal["vendor_credit", "customer_credit"]
CreditBillStatus = Literal["draft", "issued", "refunded", "void"]


class CreditBillCreate(BaseModel):
    credit_number: str = Field(min_length=1, max_length=64)
    bill_type: CreditBillType = "vendor_credit"
    partner_id: uuid.UUID | None = None
    partner_code: str | None = Field(default=None, max_length=64)
    partner_name: str = Field(default="", max_length=180)
    reference_doc: str | None = Field(default=None, max_length=120)
    reason: str = Field(min_length=1, max_length=255)
    bill_date: date = Field(default_factory=date.today)
    amount: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    tax_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    # Flexible MongoDB fields
    notes: str = Field(default="", max_length=500)
    attachment_ref: str = Field(default="", max_length=120)
    tags: list[str] = Field(default_factory=list)
    line_breakdown: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("credit_number", "currency", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("partner_code", "reference_doc", mode="before")
    @classmethod
    def normalize_optional_upper(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or None
        return value

    @field_validator("reason", "partner_name", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @property
    def total_amount(self) -> Decimal:
        return (self.amount + self.tax_amount).quantize(Decimal("0.01"))


class CreditBillRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    credit_number: str
    bill_type: CreditBillType
    partner_id: uuid.UUID | None
    partner_code: str | None
    partner_name: str
    reference_doc: str | None
    reason: str
    bill_date: date
    amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    currency: str
    status: CreditBillStatus
    issued_at: datetime | None
    refunded_at: datetime | None
    notes: str = ""
    attachment_ref: str = ""
    tags: list[str] = Field(default_factory=list)
    line_breakdown: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


class PartnerOptionRead(BaseModel):
    partner_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    synced_at: datetime


class SourceDocOptionRead(BaseModel):
    source_type: str
    doc_number: str
    partner_code: str
    partner_name: str
    total_amount: str
    currency: str
    synced_at: datetime
