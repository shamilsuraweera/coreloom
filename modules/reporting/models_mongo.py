"""Beanie / MongoDB CQRS read-model documents owned exclusively by reporting."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class AccountBalanceProjectionDocument(UUID7Document):
    """Running aggregated balance per `(tenant_id, account_code)` fed by journal events."""

    tenant_id: uuid.UUID
    account_code: str
    account_name: str
    account_type: str
    total_debit: str = "0.00"
    total_credit: str = "0.00"
    last_event_id: uuid.UUID | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "rpt_account_balances"
        indexes: tuple[str, ...] = ("tenant_id", "account_code", "account_type")


class ProcessedJournalEventDocument(UUID7Document):
    """Immutable log of ingested `accounting.journal.posted` events for idempotency & cash flow."""

    event_id: uuid.UUID
    tenant_id: uuid.UUID
    entry_number: str
    entry_date: str
    description: str = ""
    total_debit: str = "0.00"
    total_credit: str = "0.00"
    lines: list[dict[str, Any]] = Field(default_factory=list)
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "rpt_journal_events"
        indexes: tuple[str, ...] = ("event_id", "tenant_id", "entry_number")
