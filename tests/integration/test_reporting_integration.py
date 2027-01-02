"""Integration test: end-to-end CQRS Financial Statements from accounting.journal.posted."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from beanie import Document
from sqlalchemy import delete

from core.audit import AuditLogDocument
from core.backfill import replay_outbox_events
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
from modules.purchasing.schemas import PurchaseOrderCreate, PurchaseOrderLineInput
from modules.purchasing.services import PurchasingService
from modules.reporting.models_mongo import (
    AccountBalanceProjectionDocument,
    ProcessedJournalEventDocument,
)
from modules.reporting.services import ReportingService, decompress_statements_zstd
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
from modules.vendor_bills.schemas import VendorBillCreate, VendorBillPaymentInput
from modules.vendor_bills.services import VendorBillsService


@pytest.mark.integration
async def test_reporting_cqrs_financial_statements_end_to_end() -> None:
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
        ]
    )
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 35
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"rpt-{uuid.uuid7().hex[:8]}", name="Reporting Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        sales = SalesService(pg)
        po_svc = PurchasingService(pg)
        vb_svc = VendorBillsService(pg)
        cb_svc = CreditBillsService(pg)
        rpt = ReportingService()

        product = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"RPT-{uuid.uuid7().hex[:6]}",
                name="Pro Suite License",
                item_type="product",
                base_price=Decimal("500.00"),
            ),
            notify=False,
        )
        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Client Inc",
                partner_type="customer",
            ),
            notify=False,
        )
        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"VEND-{uuid.uuid7().hex[:6]}",
                name="Supplier Inc",
                partner_type="vendor",
            ),
            notify=False,
        )
        await worker.process_once()

        # 1. Sale: $500 invoiced & paid -> Revenue $500, Cash +$500, AR $0
        so = await sales.create_order(
            tenant_id=tenant_id,
            data=OrderCreate(
                order_number=f"SO-{uuid.uuid7().hex[:6].upper()}",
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
                        unit_price=Decimal("500.00"),
                    )
                ],
            ),
        )
        await sales.invoice_order(tenant_id=tenant_id, order_id=so.id, notify=False)
        await sales.mark_order_paid(tenant_id=tenant_id, order_id=so.id, notify=False)

        # 2. Purchase: $200 received, billed & paid -> Expense $200, Cash -$200, AP $0
        po = await po_svc.create_order(
            tenant_id=tenant_id,
            data=PurchaseOrderCreate(
                po_number=f"PO-{uuid.uuid7().hex[:6].upper()}",
                vendor_id=vendor.id,
                vendor_code=vendor.code,
                vendor_name=vendor.name,
                lines=[
                    PurchaseOrderLineInput(
                        item_id=product.id,
                        sku=product.sku,
                        item_name=product.name,
                        item_type="product",
                        quantity=Decimal("1.00"),
                        unit_cost=Decimal("200.00"),
                    )
                ],
            ),
        )
        await po_svc.receive_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        await po_svc.bill_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        await po_svc.pay_order(tenant_id=tenant_id, order_id=po.id, notify=False)

        # 3. Standalone vendor bill: $100 posted & paid -> Expense +$100, Cash -$100
        vb = await vb_svc.create_bill(
            tenant_id=tenant_id,
            data=VendorBillCreate(
                bill_number=f"VB-{uuid.uuid7().hex[:6].upper()}",
                vendor_id=vendor.id,
                vendor_code=vendor.code,
                vendor_name=vendor.name,
                amount=Decimal("100.00"),
            ),
        )
        await vb_svc.post_bill(tenant_id=tenant_id, bill_id=vb.id, notify=False)
        await vb_svc.record_payment(
            tenant_id=tenant_id,
            bill_id=vb.id,
            data=VendorBillPaymentInput(amount=Decimal("100.00")),
            notify=False,
        )

        # 4. Vendor credit $20 (unrefunded AP debit balance of $20, reduces Expense to $280)
        cb = await cb_svc.create_bill(
            tenant_id=tenant_id,
            data=CreditBillCreate(
                credit_number=f"CB-{uuid.uuid7().hex[:6].upper()}",
                bill_type="vendor_credit",
                partner_id=vendor.id,
                partner_code=vendor.code,
                partner_name=vendor.name,
                reason="Rebate",
                amount=Decimal("20.00"),
            ),
        )
        await cb_svc.issue_bill(tenant_id=tenant_id, bill_id=cb.id, notify=False)

        # Relay operational events -> accounting, then replay accounting.journal.posted
        # into reporting (immune to a running dev server without the new module restarted yet).
        await worker.process_once()
        await replay_outbox_events(
            pg_manager=pg,
            event_bus=bus,
            tenant_id=tenant_id,
            event_type_prefix="accounting.journal.posted",
        )
        # Replaying a second time must be 100% idempotent (no double-counting!)
        await replay_outbox_events(
            pg_manager=pg,
            event_bus=bus,
            tenant_id=tenant_id,
            event_type_prefix="accounting.journal.posted",
        )

        pnl = await rpt.get_pnl(tenant_id)
        assert pnl.total_revenue == Decimal("500.00")
        assert pnl.total_expenses == Decimal("280.00")
        assert pnl.net_income == Decimal("220.00")

        bs = await rpt.get_balance_sheet(tenant_id)
        assert bs.is_balanced is True
        assert bs.current_net_income == Decimal("220.00")
        assert bs.total_assets == bs.total_liabilities_and_equity

        cf = await rpt.get_cash_flow(tenant_id)
        assert cf.total_inflows == Decimal("500.00")
        assert cf.total_outflows == Decimal("300.00")
        assert cf.ending_cash_balance == Decimal("200.00")

        # Export zstd bundle roundtrip
        bundle = decompress_statements_zstd(await rpt.export_statements_zstd(tenant_id))
        assert bundle["profit_and_loss"]["net_income"] == "220.00"
        assert bundle["balance_sheet"]["is_balanced"] is True
        assert bundle["cash_flow"]["ending_cash_balance"] == "200.00"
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
