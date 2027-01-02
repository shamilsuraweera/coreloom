"""Integration test: unified vendor bills (standalone, partial pay, credit offset, PO sync)."""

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
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
    SalesWonDealDocument,
)
from modules.vendor_bills.models_mongo import (
    VendorBillDetailsDocument,
    VendorBillVendorProjectionDocument,
)
from modules.vendor_bills.schemas import VendorBillCreate, VendorBillPaymentInput
from modules.vendor_bills.services import VendorBillsService


@pytest.mark.integration
async def test_vendor_bills_partial_payment_credit_offset_and_po_sync() -> None:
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
        ]
    )
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 36
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"vb-{uuid.uuid7().hex[:8]}", name="Vendor Bills Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        vb_svc = VendorBillsService(pg)
        cb_svc = CreditBillsService(pg)
        po_svc = PurchasingService(pg)
        acc = AccountingService(pg)

        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"VEND-{uuid.uuid7().hex[:6]}",
                name="Office Landlord LLC",
                partner_type="vendor",
            ),
            notify=False,
        )
        product = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"VB-{uuid.uuid7().hex[:6]}",
                name="Desk Chair",
                item_type="product",
                base_price=Decimal("100.00"),
            ),
            notify=False,
        )
        await worker.process_once()

        # 1. Standalone overdue bill: $500 + $50 tax = $550
        vb_num = f"VB-{uuid.uuid7().hex[:6].upper()}"
        draft = await vb_svc.create_bill(
            tenant_id=tenant_id,
            data=VendorBillCreate(
                bill_number=vb_num,
                vendor_invoice_ref="RENT-JAN",
                vendor_id=vendor.id,
                vendor_code=vendor.code,
                vendor_name=vendor.name,
                bill_date=date.today() - timedelta(days=45),
                due_date=date.today() - timedelta(days=15),
                amount=Decimal("500.00"),
                tax_amount=Decimal("50.00"),
                tags=["rent"],
            ),
        )
        posted = await vb_svc.post_bill(tenant_id=tenant_id, bill_id=draft.id, notify=False)
        assert posted.status == "open"
        assert posted.is_overdue is True
        assert posted.aging_bucket == "1-30d"

        # Partial payment of $200 -> partially_paid, balance $350
        after_p1, pay1 = await vb_svc.record_payment(
            tenant_id=tenant_id,
            bill_id=draft.id,
            data=VendorBillPaymentInput(amount=Decimal("200.00"), reference="ACH-1"),
            notify=False,
        )
        assert pay1.payment_number == f"{vb_num}-P01"
        assert after_p1.status == "partially_paid"
        assert after_p1.balance_due == Decimal("350.00")

        # Vendor credit bill of $50 referencing vb_num -> balance drops to $300
        cb_num = f"CB-{uuid.uuid7().hex[:6].upper()}"
        cb = await cb_svc.create_bill(
            tenant_id=tenant_id,
            data=CreditBillCreate(
                credit_number=cb_num,
                bill_type="vendor_credit",
                partner_id=vendor.id,
                partner_code=vendor.code,
                partner_name=vendor.name,
                reference_doc=vb_num,
                reason="Maintenance credit",
                amount=Decimal("50.00"),
            ),
        )
        await cb_svc.issue_bill(tenant_id=tenant_id, bill_id=cb.id, notify=False)
        await worker.process_once()

        after_credit = next(b for b in await vb_svc.list_bills(tenant_id) if b.id == draft.id)
        assert after_credit.credited_amount == Decimal("50.00")
        assert after_credit.balance_due == Decimal("300.00")

        # Final payment of $300 -> paid, balance $0.00
        after_p2, _pay2 = await vb_svc.record_payment(
            tenant_id=tenant_id,
            bill_id=draft.id,
            data=VendorBillPaymentInput(amount=Decimal("300.00"), reference="ACH-2"),
            notify=False,
        )
        assert after_p2.status == "paid"
        assert after_p2.balance_due == Decimal("0.00")
        await worker.process_once()

        # Exact accounting check: 5000 = $500 ($550 - $50 credit), 2000 = $0, 1000 = -$500
        tb = {r.code: r for r in await acc.get_trial_balance(tenant_id)}
        assert tb["5000"].net_balance == Decimal("500.00")
        assert tb["2000"].net_balance == Decimal("0.00")
        assert tb["1000"].net_balance == Decimal("-500.00")

        # 2. PO-backed bill ($100) mirrors into vendor_bills with NO double-posted AP
        po_num = f"PO-{uuid.uuid7().hex[:6].upper()}"
        po = await po_svc.create_order(
            tenant_id=tenant_id,
            data=PurchaseOrderCreate(
                po_number=po_num,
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
                        unit_cost=Decimal("100.00"),
                    )
                ],
            ),
        )
        await po_svc.receive_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        await po_svc.bill_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        await worker.process_once()

        mirrored = next(
            (b for b in await vb_svc.list_bills(tenant_id) if b.reference_doc == po_num), None
        )
        assert mirrored is not None
        assert mirrored.source_type == "purchase_order"
        assert mirrored.status == "open"
        assert mirrored.balance_due == Decimal("100.00")

        # AP must be EXACTLY -$100.00 (NOT -$200.00 — zero double-posting!)
        tb2 = {r.code: r for r in await acc.get_trial_balance(tenant_id)}
        assert tb2["2000"].net_balance == Decimal("-100.00")

        # Paying the PO marks the mirrored vendor bill paid automatically
        await po_svc.pay_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        await worker.process_once()
        mirrored_paid = next(
            b for b in await vb_svc.list_bills(tenant_id) if b.reference_doc == po_num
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
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
