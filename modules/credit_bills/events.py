"""Domain event subscribers and constants for the credit_bills module."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.credit_bills.services import (
    CREDIT_BILL_ISSUED,
    CREDIT_BILL_REFUNDED,
    CreditBillsService,
)

__all__ = [
    "CREDIT_BILL_ISSUED",
    "CREDIT_BILL_REFUNDED",
    "handle_expense_approved",
    "handle_partner_created",
    "handle_purchase_order_billed",
    "handle_sales_order_invoiced",
]


async def handle_partner_created(event: DomainEvent) -> None:
    await CreditBillsService(get_postgres_manager()).sync_partner_projection(event)


async def handle_sales_order_invoiced(event: DomainEvent) -> None:
    await CreditBillsService(get_postgres_manager()).sync_source_doc(
        event, source_type="sales_invoice"
    )


async def handle_purchase_order_billed(event: DomainEvent) -> None:
    await CreditBillsService(get_postgres_manager()).sync_source_doc(
        event, source_type="purchase_bill"
    )


async def handle_expense_approved(event: DomainEvent) -> None:
    await CreditBillsService(get_postgres_manager()).sync_source_doc(event, source_type="expense")
