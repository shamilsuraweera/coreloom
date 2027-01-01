"""Domain event subscribers and constants for the crm module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.crm.services import LEAD_WON, CrmService

__all__ = ["LEAD_WON", "handle_partner_created", "handle_sales_order_invoiced"]


async def handle_partner_created(event: DomainEvent) -> None:
    """Sync customer/both partners from master_data into CRM projections."""
    await CrmService(get_postgres_manager()).sync_partner_projection(event)


async def handle_sales_order_invoiced(event: DomainEvent) -> None:
    """Record invoiced sales orders and update linked lead activity timelines."""
    await CrmService(get_postgres_manager()).sync_sales_order_invoiced(event)
