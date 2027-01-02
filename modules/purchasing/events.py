"""Domain event subscribers and constants for the purchasing module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.purchasing.services import PO_BILLED, PO_RECEIVED, PurchasingService

__all__ = [
    "PO_BILLED",
    "PO_RECEIVED",
    "handle_item_created",
    "handle_partner_created",
    "handle_stock_adjusted",
    "handle_stock_low",
]


async def handle_item_created(event: DomainEvent) -> None:
    """Sync new master_data items into purchasing's MongoDB catalog projection."""
    await PurchasingService(get_postgres_manager()).sync_item_projection(event)


async def handle_partner_created(event: DomainEvent) -> None:
    """Sync vendor/both partners from master_data into purchasing's vendor projection."""
    await PurchasingService(get_postgres_manager()).sync_vendor_projection(event)


async def handle_stock_low(event: DomainEvent) -> None:
    """Track low-stock reorder alerts emitted by inventory."""
    await PurchasingService(get_postgres_manager()).sync_low_stock_alert(event)


async def handle_stock_adjusted(event: DomainEvent) -> None:
    """Auto-resolve open reorder alerts when stock recovers above reorder level."""
    await PurchasingService(get_postgres_manager()).sync_stock_adjusted(event)
