"""Domain event subscribers and constants for the vendor_bills module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.vendor_bills.services import (
    VENDOR_BILL_PAID,
    VENDOR_BILL_POSTED,
    VendorBillsService,
)

__all__ = [
    "VENDOR_BILL_PAID",
    "VENDOR_BILL_POSTED",
    "handle_credit_bill_issued",
    "handle_partner_created",
    "handle_purchase_order_billed",
    "handle_purchase_order_paid",
]


async def handle_partner_created(event: DomainEvent) -> None:
    await VendorBillsService(get_postgres_manager()).sync_vendor_projection(event)


async def handle_purchase_order_billed(event: DomainEvent) -> None:
    await VendorBillsService(get_postgres_manager()).sync_purchase_order_billed(event)


async def handle_purchase_order_paid(event: DomainEvent) -> None:
    await VendorBillsService(get_postgres_manager()).sync_purchase_order_paid(event)


async def handle_credit_bill_issued(event: DomainEvent) -> None:
    await VendorBillsService(get_postgres_manager()).sync_vendor_credit_issued(event)
