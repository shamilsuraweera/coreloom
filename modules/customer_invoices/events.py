"""Domain event subscribers and constants for the customer_invoices module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.customer_invoices.services import (
    CUSTOMER_INVOICE_PAID,
    CUSTOMER_INVOICE_POSTED,
    CustomerInvoicesService,
)

__all__ = [
    "CUSTOMER_INVOICE_PAID",
    "CUSTOMER_INVOICE_POSTED",
    "handle_credit_bill_issued",
    "handle_partner_created",
    "handle_sales_order_invoiced",
    "handle_sales_order_paid",
]


async def handle_partner_created(event: DomainEvent) -> None:
    await CustomerInvoicesService(get_postgres_manager()).sync_customer_projection(event)


async def handle_sales_order_invoiced(event: DomainEvent) -> None:
    await CustomerInvoicesService(get_postgres_manager()).sync_sales_order_invoiced(event)


async def handle_sales_order_paid(event: DomainEvent) -> None:
    await CustomerInvoicesService(get_postgres_manager()).sync_sales_order_paid(event)


async def handle_credit_bill_issued(event: DomainEvent) -> None:
    await CustomerInvoicesService(get_postgres_manager()).sync_customer_credit_issued(event)
