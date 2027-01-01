"""Public Pydantic v2 schemas and double-entry validators for accounting."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

AccountType = Literal["asset", "liability", "equity", "revenue", "expense"]
JournalStatus = Literal["draft", "posted"]


class AccountCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=160)
    account_type: AccountType
    currency: str = Field(default="USD", min_length=3, max_length=3)

    @field_validator("code", "currency", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class AccountRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    account_type: AccountType
    currency: str
    is_active: bool
    created_at: datetime


class JournalLineInput(BaseModel):
    account_code: str = Field(min_length=1, max_length=32)
    debit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), decimal_places=2)
    credit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), decimal_places=2)
    memo: str = Field(default="", max_length=255)

    @field_validator("account_code", mode="before")
    @classmethod
    def upper_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def require_single_side_amount(self) -> JournalLineInput:
        if self.debit > 0 and self.credit > 0:
            raise ValueError("A journal line cannot have both debit and credit > 0.")
        if self.debit == 0 and self.credit == 0:
            raise ValueError("A journal line must specify either a debit or a credit > 0.")
        return self


class JournalEntryCreate(BaseModel):
    entry_number: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=255)
    entry_date: date = Field(default_factory=date.today)
    reference: str | None = Field(default=None, max_length=120)
    lines: list[JournalLineInput] = Field(min_length=2)

    @field_validator("entry_number", mode="before")
    @classmethod
    def normalize_number(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_double_entry_balance(self) -> JournalEntryCreate:
        total_debit = sum((line.debit for line in self.lines), Decimal("0.00"))
        total_credit = sum((line.credit for line in self.lines), Decimal("0.00"))
        if total_debit <= 0:
            raise ValueError("Journal entry total must be greater than zero.")
        if total_debit != total_credit:
            raise ValueError(
                f"Unbalanced journal entry: debits ({total_debit}) != credits ({total_credit})."
            )
        return self


class JournalLineRead(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    account_code: str
    account_name: str
    debit: Decimal
    credit: Decimal
    memo: str


class JournalEntryRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    entry_number: str
    description: str
    entry_date: date
    reference: str | None
    status: JournalStatus
    total_debit: Decimal
    total_credit: Decimal
    posted_at: datetime | None
    lines: list[JournalLineRead] = Field(default_factory=list)


class TrialBalanceRow(BaseModel):
    account_id: uuid.UUID
    code: str
    name: str
    account_type: AccountType
    total_debit: Decimal
    total_credit: Decimal
    net_balance: Decimal


class ItemProjectionRead(BaseModel):
    item_id: uuid.UUID
    sku: str
    name: str
    item_type: str
    base_price: str
    currency: str
    default_account_code: str
    synced_at: datetime


class PartnerProjectionRead(BaseModel):
    partner_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    default_control_account: str
    synced_at: datetime
