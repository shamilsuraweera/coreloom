"""Domain event subscribers and constants for the sales module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.sales.services import ORDER_INVOICED, SalesService

__all__ = [
    "ORDER_INVOICED",
    "handle_crm_lead_won",
    "handle_item_created",
    "handle_partner_created",
]


async def handle_item_created(event: DomainEvent) -> None:
    """Sync new master_data items into sales' MongoDB catalog projection."""
    await SalesService(get_postgres_manager()).sync_item_projection(event)


async def handle_partner_created(event: DomainEvent) -> None:
    """Sync customer/both master_data partners into sales' MongoDB customer projection."""
    await SalesService(get_postgres_manager()).sync_customer_projection(event)


async def handle_crm_lead_won(event: DomainEvent) -> None:
    """Queue won CRM deals in MongoDB for follow-up sales order creation."""
    await SalesService(get_postgres_manager()).sync_won_deal(event)
