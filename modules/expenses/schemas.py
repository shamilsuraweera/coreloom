"""Public Pydantic v2 schemas and contracts for the expenses module."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

ExpenseStatus = Literal["draft", "submitted", "approved", "rejected", "paid"]
PaymentMethod = Literal["corporate_card", "bank_transfer", "cash", "reimbursement"]


class CategoryCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=120)
    gl_account_code: str = Field(default="5000", min_length=1, max_length=32)

    @field_validator("code", "gl_account_code", mode="before")
    @classmethod
    def upper_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class CategoryRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    gl_account_code: str
    is_active: bool
    created_at: datetime


class ExpenseCreate(BaseModel):
    expense_number: str = Field(min_length=1, max_length=64)
    category_id: uuid.UUID
    description: str = Field(min_length=1, max_length=255)
    expense_date: date = Field(default_factory=date.today)
    amount: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    tax_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    payment_method: PaymentMethod = "bank_transfer"
    vendor_id: uuid.UUID | None = None
    vendor_code: str | None = Field(default=None, max_length=64)
    vendor_name: str | None = Field(default=None, max_length=180)
    # Flexible MongoDB receipt details
    receipt_reference: str = Field(default="", max_length=120)
    receipt_filename: str = Field(default="", max_length=255)
    notes: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list)
    line_breakdown: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("expense_number", "currency", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("vendor_code", mode="before")
    @classmethod
    def normalize_vendor_code(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or None
        return value

    @field_validator("description", mode="before")
    @classmethod
    def strip_desc(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @property
    def total_amount(self) -> Decimal:
        return (self.amount + self.tax_amount).quantize(Decimal("0.01"))


class ExpenseRejectInput(BaseModel):
    reason: str = Field(min_length=1, max_length=255)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ExpensePayInput(BaseModel):
    payment_method: PaymentMethod | None = None
    paid_date: date = Field(default_factory=date.today)
    payment_reference: str = Field(default="", max_length=120)


class ExpenseRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    expense_number: str
    category_id: uuid.UUID
    category_code: str
    category_name: str
    gl_account_code: str
    vendor_id: uuid.UUID | None
    vendor_code: str | None
    vendor_name: str | None
    description: str
    expense_date: date
    amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    currency: str
    payment_method: PaymentMethod
    status: ExpenseStatus
    rejection_reason: str | None
    approved_at: datetime | None
    paid_at: datetime | None
    # Enriched from MongoDB receipt document
    receipt_reference: str = ""
    receipt_filename: str = ""
    notes: str = ""
    tags: list[str] = Field(default_factory=list)
    line_breakdown: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


class ExpenseVendorOption(BaseModel):
    partner_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    synced_at: datetime


class ExpenseCategorySummary(BaseModel):
    category_code: str
    category_name: str
    gl_account_code: str
    expense_count: int
    total_amount: Decimal


class ExpenseSummaryRead(BaseModel):
    total_count: int
    draft_total: Decimal
    submitted_total: Decimal
    approved_total: Decimal
    paid_total: Decimal
    rejected_total: Decimal
    by_category: list[ExpenseCategorySummary] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ensure_precision(self) -> ExpenseSummaryRead:
        return self
