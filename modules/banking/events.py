"""Domain event subscribers for the banking module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.banking.services import BANK_ADJUSTMENT_POSTED, BankingService

__all__ = ["BANK_ADJUSTMENT_POSTED", "handle_journal_posted"]


async def handle_journal_posted(event: DomainEvent) -> None:
    """Capture posted cash/bank GL movements into banking's reconciliation ledger."""
    await BankingService(get_postgres_manager()).ingest_journal_posted(event)
