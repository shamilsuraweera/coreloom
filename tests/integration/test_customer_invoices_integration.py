"""Integration test: unified customer invoices (standalone, partial pay, credit offset, SO sync)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from beanie import Document
from sqlalchemy import delete

from core.audit import AuditLogDocument
from core.config import get_settings
from core.database import MongoManager, get_postgres_manager
from core.events import EventBus, OutboxEvent, OutboxRelayWorker
from core.kernel import ModuleRegistry
from core.tenant import Tenant
from modules.accounting.models_mongo import (
    CatalogItemProjectionDocument,
    PartnerLedgerProjectionDocument,
)
from modules.accounting.models_pg import JournalEntry
from modules.accounting.services import AccountingService
from modules.credit_bills.models_mongo import (
    CreditBillDetailsDocument,
    CreditBillPartnerProjectionDocument,
    CreditBillSourceProjectionDocument,
)
from modules.credit_bills.schemas import CreditBillCreate
from modules.credit_bills.services import CreditBillsService
from modules.crm.models_mongo import (
    CrmActivityTimelineDocument,
    CrmOrderProjectionDocument,
    CrmPartnerProjectionDocument,
)
from modules.customer_invoices.models_mongo import (
    CustomerInvoiceCustomerProjectionDocument,
    CustomerInvoiceDetailsDocument,
)
from modules.customer_invoices.schemas import CustomerInvoiceCreate, CustomerInvoicePaymentInput
from modules.customer_invoices.services import CustomerInvoicesService
from modules.expenses.models_mongo import (
    ExpenseReceiptDocument,
    ExpenseVendorProjectionDocument,
)
from modules.inventory.models_mongo import StockItemMetaDocument
from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.schemas import ItemCreate, PartnerCreate
from modules.master_data.services import MasterDataService
from modules.purchasing.models_mongo import (
    PurchaseItemProjectionDocument,
    PurchaseOrderDetailsDocument,
    PurchaseReorderAlertDocument,
    PurchaseVendorProjectionDocument,
)
from modules.reporting.models_mongo import (
    AccountBalanceProjectionDocument,
    ProcessedJournalEventDocument,
)
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
    SalesWonDealDocument,
)
from modules.sales.schemas import OrderCreate, OrderLineInput
from modules.sales.services import SalesService
from modules.vendor_bills.models_mongo import (
    VendorBillDetailsDocument,
    VendorBillVendorProjectionDocument,
)


@pytest.mark.integration
async def test_customer_invoices_partial_payment_credit_offset_and_so_sync() -> None:
    settings = get_settings()
    pg = get_postgres_manager()
    pg.init()
    mongo = MongoManager(settings)
    registry = ModuleRegistry()
    registry.discover_and_load(
        [
            "master_data",
            "accounting",
            "sales",
            "crm",
            "inventory",
            "expenses",
            "purchasing",
            "credit_bills",
            "vendor_bills",
            "reporting",
            "customer_invoices",
        ]
    )
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 41
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"ci-{uuid.uuid7().hex[:8]}", name="Customer Invoices Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        ci_svc = CustomerInvoicesService(pg)
        cb_svc = CreditBillsService(pg)
        sales_svc = SalesService(pg)
        acc = AccountingService(pg)

        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Acme Retail Corp",
                partner_type="customer",
            ),
            notify=False,
        )
        product = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"CI-{uuid.uuid7().hex[:6]}",
                name="Pro License Box",
                item_type="product",
                base_price=Decimal("200.00"),
            ),
            notify=False,
        )
        await worker.process_once()

        # 1. Standalone overdue invoice: $600 + $60 tax = $660 (default revenue GL 4000)
        inv_num = f"CINV-{uuid.uuid7().hex[:6].upper()}"
        draft = await ci_svc.create_invoice(
            tenant_id=tenant_id,
            data=CustomerInvoiceCreate(
                invoice_number=inv_num,
                customer_id=customer.id,
                customer_code=customer.code,
                customer_name=customer.name,
                invoice_date=date.today() - timedelta(days=45),
                due_date=date.today() - timedelta(days=15),
                amount=Decimal("600.00"),
                tax_amount=Decimal("60.00"),
                tags=["retainer"],
            ),
        )
        posted = await ci_svc.post_invoice(tenant_id=tenant_id, invoice_id=draft.id, notify=False)
        assert posted.status == "open"
        assert posted.is_overdue is True
        assert posted.aging_bucket == "1-30d"

        # Partial payment of $250 -> partially_paid, balance $410
        after_r1, pay1 = await ci_svc.record_payment(
            tenant_id=tenant_id,
            invoice_id=draft.id,
            data=CustomerInvoicePaymentInput(amount=Decimal("250.00"), reference="WIRE-1"),
            notify=False,
        )
        assert pay1.payment_number == f"{inv_num}-R01"
        assert after_r1.status == "partially_paid"
        assert after_r1.balance_due == Decimal("410.00")

        # Customer credit note of $60 referencing inv_num -> balance drops to $350
        cb_num = f"CCN-{uuid.uuid7().hex[:6].upper()}"
        cb = await cb_svc.create_bill(
            tenant_id=tenant_id,
            data=CreditBillCreate(
                credit_number=cb_num,
                bill_type="customer_credit",
                partner_id=customer.id,
                partner_code=customer.code,
                partner_name=customer.name,
                reference_doc=inv_num,
                reason="Volume rebate",
                amount=Decimal("60.00"),
            ),
        )
        await cb_svc.issue_bill(tenant_id=tenant_id, bill_id=cb.id, notify=False)
        await worker.process_once()

        after_credit = next(i for i in await ci_svc.list_invoices(tenant_id) if i.id == draft.id)
        assert after_credit.credited_amount == Decimal("60.00")
        assert after_credit.balance_due == Decimal("350.00")

        # Final payment of $350 -> paid, balance $0.00
        after_r2, _pay2 = await ci_svc.record_payment(
            tenant_id=tenant_id,
            invoice_id=draft.id,
            data=CustomerInvoicePaymentInput(amount=Decimal("350.00"), reference="WIRE-2"),
            notify=False,
        )
        assert after_r2.status == "paid"
        assert after_r2.balance_due == Decimal("0.00")
        await worker.process_once()

        # Exact accounting check: 4000 = -$600 (-$660 + $60 credit), 1200 = $0, 1000 = $600
        tb = {r.code: r for r in await acc.get_trial_balance(tenant_id)}
        assert tb["4000"].net_balance == Decimal("-600.00")
        assert tb["1200"].net_balance == Decimal("0.00")
        assert tb["1000"].net_balance == Decimal("600.00")

        # 2. SO-backed invoice ($200) mirrors into customer_invoices with NO double-posted AR
        so_num = f"SO-{uuid.uuid7().hex[:6].upper()}"
        so = await sales_svc.create_order(
            tenant_id=tenant_id,
            data=OrderCreate(
                order_number=so_num,
                customer_id=customer.id,
                customer_code=customer.code,
                customer_name=customer.name,
                lines=[
                    OrderLineInput(
                        item_id=product.id,
                        sku=product.sku,
                        item_name=product.name,
                        item_type="product",
                        quantity=Decimal("1.00"),
                        unit_price=Decimal("200.00"),
                    )
                ],
            ),
        )
        await sales_svc.invoice_order(tenant_id=tenant_id, order_id=so.id, notify=False)
        await worker.process_once()

        mirrored = next(
            (i for i in await ci_svc.list_invoices(tenant_id) if i.reference_doc == so_num), None
        )
        assert mirrored is not None
        assert mirrored.invoice_number == f"SOINV-{so_num}"
        assert mirrored.source_type == "sales_order"
        assert mirrored.status == "open"
        assert mirrored.balance_due == Decimal("200.00")

        # AR must be EXACTLY $200.00 (NOT $400.00 — zero double-posting!)
        tb2 = {r.code: r for r in await acc.get_trial_balance(tenant_id)}
        assert tb2["1200"].net_balance == Decimal("200.00")

        # Paying the sales order marks the mirrored customer invoice paid automatically
        await sales_svc.mark_order_paid(tenant_id=tenant_id, order_id=so.id, notify=False)
        await worker.process_once()
        mirrored_paid = next(
            i for i in await ci_svc.list_invoices(tenant_id) if i.reference_doc == so_num
        )
        assert mirrored_paid.status == "paid"
        assert mirrored_paid.balance_due == Decimal("0.00")
    finally:
        if tenant_id is not None:
            await ItemAttributesDocument.find({"tenant_id": tenant_id}).delete()
            await PartnerProfileDocument.find({"tenant_id": tenant_id}).delete()
            await CatalogItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PartnerLedgerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesCustomerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesOrderDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await SalesWonDealDocument.find({"tenant_id": tenant_id}).delete()
            await CrmActivityTimelineDocument.find({"tenant_id": tenant_id}).delete()
            await CrmPartnerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await CrmOrderProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await StockItemMetaDocument.find({"tenant_id": tenant_id}).delete()
            await ExpenseReceiptDocument.find({"tenant_id": tenant_id}).delete()
            await ExpenseVendorProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PurchaseItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PurchaseVendorProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PurchaseOrderDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await PurchaseReorderAlertDocument.find({"tenant_id": tenant_id}).delete()
            await CreditBillDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await CreditBillPartnerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await CreditBillSourceProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await VendorBillDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await VendorBillVendorProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await CustomerInvoiceDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await CustomerInvoiceCustomerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await AccountBalanceProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await ProcessedJournalEventDocument.find({"tenant_id": tenant_id}).delete()
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
