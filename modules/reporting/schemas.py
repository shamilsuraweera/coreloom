"""Public Pydantic v2 schemas for financial statements and exports."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class StatementLine(BaseModel):
    account_code: str
    account_name: str
    account_type: str
    balance: Decimal


class ProfitAndLossReport(BaseModel):
    revenue_lines: list[StatementLine] = Field(default_factory=list)
    expense_lines: list[StatementLine] = Field(default_factory=list)
    total_revenue: Decimal
    total_expenses: Decimal
    net_income: Decimal
    generated_at: datetime


class BalanceSheetReport(BaseModel):
    asset_lines: list[StatementLine] = Field(default_factory=list)
    liability_lines: list[StatementLine] = Field(default_factory=list)
    equity_lines: list[StatementLine] = Field(default_factory=list)
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal
    current_net_income: Decimal
    total_liabilities_and_equity: Decimal
    is_balanced: bool
    generated_at: datetime


class CashFlowItem(BaseModel):
    entry_number: str
    entry_date: str
    description: str
    direction: str  # "inflow" | "outflow"
    amount: Decimal


class CashFlowReport(BaseModel):
    cash_account_code: str = "1000"
    total_inflows: Decimal
    total_outflows: Decimal
    net_cash_change: Decimal
    ending_cash_balance: Decimal
    items: list[CashFlowItem] = Field(default_factory=list)
    generated_at: datetime


class JournalFeedItem(BaseModel):
    event_id: uuid.UUID
    entry_number: str
    entry_date: str
    description: str
    total_debit: str
    total_credit: str
    lines: list[dict[str, Any]] = Field(default_factory=list)
    recorded_at: datetime
