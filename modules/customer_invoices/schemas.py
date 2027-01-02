"""Public Pydantic v2 schemas and contracts for the customer_invoices module."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

InvoiceSourceType = Literal["standalone", "sales_order"]
InvoiceStatus = Literal["draft", "open", "partially_paid", "paid", "void"]
InvoicePaymentMethod = Literal["bank_transfer", "corporate_card", "cash", "check"]


class CustomerInvoiceCreate(BaseModel):
    invoice_number: str = Field(min_length=1, max_length=64)
    customer_id: uuid.UUID | None = None
    customer_code: str | None = Field(default=None, max_length=64)
    customer_name: str = Field(default="", max_length=180)
    revenue_account_code: str = Field(default="4000", min_length=1, max_length=32)
    invoice_date: date = Field(default_factory=date.today)
    due_date: date | None = None
    amount: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    tax_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    # Flexible MongoDB fields
    notes: str = Field(default="", max_length=500)
    attachment_ref: str = Field(default="", max_length=120)
    tags: list[str] = Field(default_factory=list)
    line_items: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("invoice_number", "currency", "revenue_account_code", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("customer_code", mode="before")
    @classmethod
    def normalize_opt(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or None
        return value

    @field_validator("customer_name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @property
    def total_amount(self) -> Decimal:
        return (self.amount + self.tax_amount).quantize(Decimal("0.01"))


class CustomerInvoicePaymentInput(BaseModel):
    amount: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    payment_method: InvoicePaymentMethod = "bank_transfer"
    payment_date: date = Field(default_factory=date.today)
    reference: str = Field(default="", max_length=120)


class CustomerInvoicePaymentRead(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_number: str
    payment_number: str
    amount: Decimal
    payment_method: InvoicePaymentMethod
    payment_date: date
    reference: str
    occurred_at: datetime


class CustomerInvoiceRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    invoice_number: str
    source_type: InvoiceSourceType
    reference_doc: str | None
    customer_id: uuid.UUID | None
    customer_code: str | None
    customer_name: str
    revenue_account_code: str
    invoice_date: date
    due_date: date
    amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    amount_paid: Decimal
    credited_amount: Decimal
    balance_due: Decimal
    currency: str
    status: InvoiceStatus
    is_overdue: bool
    aging_bucket: str
    posted_at: datetime | None
    paid_at: datetime | None
    notes: str = ""
    attachment_ref: str = ""
    tags: list[str] = Field(default_factory=list)
    line_items: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


class CustomerInvoiceCustomerOption(BaseModel):
    partner_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    synced_at: datetime
