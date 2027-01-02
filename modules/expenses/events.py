"""Domain event subscribers and constants for the expenses module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.expenses.services import EXPENSE_APPROVED, EXPENSE_PAID, ExpensesService

__all__ = ["EXPENSE_APPROVED", "EXPENSE_PAID", "handle_partner_created"]


async def handle_partner_created(event: DomainEvent) -> None:
    """Sync vendor/both partners from master_data into expenses' MongoDB projection."""
    await ExpensesService(get_postgres_manager()).sync_vendor_projection(event)
