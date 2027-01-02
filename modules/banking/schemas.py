"""Public Pydantic v2 schemas and contracts for the banking module."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

StatementLineStatus = Literal["unmatched", "reconciled", "ignored"]
LedgerMovementStatus = Literal["unmatched", "reconciled"]
ReconciliationSessionStatus = Literal["open", "closed"]
AdjustmentDirection = Literal["outflow", "inflow"]


class BankAccountCreate(BaseModel):
    account_code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=120)
    institution: str = Field(default="", max_length=120)
    account_number_last4: str = Field(default="", max_length=4)
    gl_account_code: str = Field(default="1000", min_length=1, max_length=32)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    opening_balance: Decimal = Field(default=Decimal("0.00"), decimal_places=2)
    # Flexible MongoDB fields
    routing_ref: str = Field(default="", max_length=64)
    notes: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("account_code", "gl_account_code", "currency", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("name", "institution", "routing_ref", "notes", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("account_number_last4", mode="before")
    @classmethod
    def normalize_last4(cls, value: object) -> object:
        if isinstance(value, str):
            digits = "".join(ch for ch in value if ch.isdigit())
            return digits[-4:]
        return value


class BankAccountRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    account_code: str
    name: str
    institution: str
    account_number_last4: str
    gl_account_code: str
    currency: str
    opening_balance: Decimal
    is_active: bool
    routing_ref: str = ""
    notes: str = ""
    tags: list[str] = Field(default_factory=list)
    created_at: datetime


class StatementLineImportInput(BaseModel):
    external_ref: str = Field(default="", max_length=120)
    txn_date: date
    description: str = Field(min_length=1, max_length=255)
    amount: Decimal = Field(decimal_places=2)
    balance_after: Decimal | None = Field(default=None, decimal_places=2)

    @field_validator("external_ref", "description", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("amount")
    @classmethod
    def non_zero_amount(cls, value: Decimal) -> Decimal:
        if value == Decimal("0.00"):
            raise ValueError("Statement line amount cannot be 0.00.")
        return value.quantize(Decimal("0.01"))


class StatementCsvImportRequest(BaseModel):
    filename: str = Field(default="statement.csv", min_length=1, max_length=180)
    csv_content: str = Field(min_length=1)


class StatementImportResult(BaseModel):
    batch_id: uuid.UUID
    bank_account_id: uuid.UUID
    filename: str
    total_rows: int
    imported_count: int
    skipped_duplicates: int
    imported_at: datetime


class BankStatementLineRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    bank_account_id: uuid.UUID
    external_ref: str
    txn_date: date
    description: str
    amount: Decimal
    balance_after: Decimal | None
    status: StatementLineStatus
    matched_entry_number: str | None
    matched_at: datetime | None
    created_at: datetime


class BankLedgerMovementRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    entry_number: str
    entry_date: date
    gl_account_code: str
    description: str
    reference: str
    amount: Decimal
    source_event_id: uuid.UUID
    status: LedgerMovementStatus
    matched_statement_line_id: uuid.UUID | None
    matched_at: datetime | None


class MatchPairRequest(BaseModel):
    statement_line_id: uuid.UUID
    ledger_movement_id: uuid.UUID


class MatchSuggestion(BaseModel):
    statement_line_id: uuid.UUID
    ledger_movement_id: uuid.UUID
    amount: Decimal
    date_diff_days: int
    score: int
    statement_description: str
    entry_number: str


class AutoMatchResult(BaseModel):
    matched_count: int
    matched_pairs: list[MatchPairRequest]


class BankAdjustmentCreate(BaseModel):
    statement_line_id: uuid.UUID
    offset_account_code: str = Field(default="", max_length=32)
    memo: str = Field(default="", max_length=255)

    @field_validator("offset_account_code", mode="before")
    @classmethod
    def upper_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("memo", mode="before")
    @classmethod
    def strip_memo(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class BankReconciliationSummary(BaseModel):
    bank_account_id: uuid.UUID
    account_code: str
    gl_account_code: str
    currency: str
    opening_balance: Decimal
    statement_ending_balance: Decimal
    reconciled_balance: Decimal
    book_balance: Decimal
    unmatched_statement_total: Decimal
    unmatched_book_total: Decimal
    difference: Decimal
    unmatched_statement_count: int
    unmatched_book_count: int
    reconciled_pair_count: int


class ReconciliationSessionCreate(BaseModel):
    statement_date: date = Field(default_factory=date.today)
    statement_ending_balance: Decimal = Field(decimal_places=2)
    notes: str = Field(default="", max_length=500)


class ReconciliationSessionRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    bank_account_id: uuid.UUID
    session_number: str
    statement_date: date
    statement_ending_balance: Decimal
    book_balance: Decimal
    reconciled_balance: Decimal
    difference: Decimal
    status: ReconciliationSessionStatus
    notes: str
    closed_at: datetime | None
    created_at: datetime
