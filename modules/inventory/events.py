"""Domain event subscribers and constants for the inventory module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.inventory.services import STOCK_ADJUSTED, STOCK_LOW, InventoryService

__all__ = ["STOCK_ADJUSTED", "STOCK_LOW", "handle_item_created", "handle_sales_order_invoiced"]


async def handle_item_created(event: DomainEvent) -> None:
    """Create a tracked zero-balance stock item when a product is added in master_data."""
    await InventoryService(get_postgres_manager()).sync_item_created(event)


async def handle_sales_order_invoiced(event: DomainEvent) -> None:
    """Deduct stock balances idempotently when a sales order is invoiced."""
    await InventoryService(get_postgres_manager()).handle_sales_invoice(event)
