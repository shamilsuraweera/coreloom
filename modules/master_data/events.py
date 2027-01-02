"""Domain event names and subscribers for the master_data module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.master_data.services import ITEM_CREATED, PARTNER_CREATED, MasterDataService

__all__ = ["ITEM_CREATED", "PARTNER_CREATED", "handle_crm_lead_won"]


async def handle_crm_lead_won(event: DomainEvent) -> None:
    """Create a customer partner when an unlinked CRM lead transitions to won."""
    await MasterDataService(get_postgres_manager()).ensure_customer_from_won_lead(event)
