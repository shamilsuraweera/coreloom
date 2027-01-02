"""Domain event subscribers wired to the Coreloom EventBus (strict module boundary)."""

from __future__ import annotations

from core.database import get_postgres_manager
from core.events import DomainEvent
from modules.accounting.services import JOURNAL_POSTED, AccountingService

__all__ = [
    "JOURNAL_POSTED",
    "handle_bank_adjustment_posted",
    "handle_credit_bill_issued",
    "handle_credit_bill_refunded",
    "handle_customer_invoice_paid",
    "handle_customer_invoice_posted",
    "handle_expense_approved",
    "handle_expense_paid",
    "handle_item_created",
    "handle_partner_created",
    "handle_purchase_order_billed",
    "handle_purchase_order_paid",
    "handle_sales_order_invoiced",
    "handle_sales_order_paid",
    "handle_vendor_bill_paid",
    "handle_vendor_bill_posted",
]


async def handle_item_created(event: DomainEvent) -> None:
    """Sync new master_data catalog items into accounting's MongoDB read projection."""
    service = AccountingService(get_postgres_manager())
    await service.sync_item_projection(event)


async def handle_partner_created(event: DomainEvent) -> None:
    """Sync new master_data partners into accounting's AR/AP MongoDB projection."""
    service = AccountingService(get_postgres_manager())
    await service.sync_partner_projection(event)


async def handle_sales_order_invoiced(event: DomainEvent) -> None:
    """Auto-post balanced AR / Revenue double-entry journal for invoiced sales orders."""
    service = AccountingService(get_postgres_manager())
    await service.post_sales_invoice_journal(event)


async def handle_sales_order_paid(event: DomainEvent) -> None:
    """Auto-post DR Cash & Bank / CR Accounts Receivable for paid sales orders."""
    service = AccountingService(get_postgres_manager())
    await service.post_sales_payment_journal(event)


async def handle_expense_approved(event: DomainEvent) -> None:
    """Auto-post DR Expense / CR Accounts Payable for approved expenses."""
    service = AccountingService(get_postgres_manager())
    await service.post_expense_approved_journal(event)


async def handle_expense_paid(event: DomainEvent) -> None:
    """Auto-post DR Accounts Payable / CR Cash & Bank for paid expenses."""
    service = AccountingService(get_postgres_manager())
    await service.post_expense_paid_journal(event)


async def handle_purchase_order_billed(event: DomainEvent) -> None:
    """Auto-post DR Operating Expenses / CR Accounts Payable for billed purchase orders."""
    service = AccountingService(get_postgres_manager())
    await service.post_purchase_bill_journal(event)


async def handle_purchase_order_paid(event: DomainEvent) -> None:
    """Auto-post DR Accounts Payable / CR Cash & Bank for paid purchase orders."""
    service = AccountingService(get_postgres_manager())
    await service.post_purchase_payment_journal(event)


async def handle_credit_bill_issued(event: DomainEvent) -> None:
    """Auto-post AP/AR reversal journal for issued credit bills and credit notes."""
    service = AccountingService(get_postgres_manager())
    await service.post_credit_bill_issued_journal(event)


async def handle_credit_bill_refunded(event: DomainEvent) -> None:
    """Auto-post cash refund settlement journal for refunded credit bills."""
    service = AccountingService(get_postgres_manager())
    await service.post_credit_bill_refunded_journal(event)


async def handle_vendor_bill_posted(event: DomainEvent) -> None:
    """Auto-post DR Operating Expenses / CR AP for standalone vendor bills."""
    service = AccountingService(get_postgres_manager())
    await service.post_vendor_bill_posted_journal(event)


async def handle_vendor_bill_paid(event: DomainEvent) -> None:
    """Auto-post DR Accounts Payable / CR Cash for partial or full vendor bill payments."""
    service = AccountingService(get_postgres_manager())
    await service.post_vendor_bill_paid_journal(event)


async def handle_customer_invoice_posted(event: DomainEvent) -> None:
    """Auto-post DR Accounts Receivable / CR Revenue for standalone customer invoices."""
    service = AccountingService(get_postgres_manager())
    await service.post_customer_invoice_posted_journal(event)


async def handle_customer_invoice_paid(event: DomainEvent) -> None:
    """Auto-post DR Cash & Bank / CR Accounts Receivable for customer receipts."""
    service = AccountingService(get_postgres_manager())
    await service.post_customer_invoice_paid_journal(event)


async def handle_bank_adjustment_posted(event: DomainEvent) -> None:
    """Auto-post bank fee or interest income adjustment journals."""
    service = AccountingService(get_postgres_manager())
    await service.post_bank_adjustment_journal(event)
