"""Integration test: vendor credit bills & customer credit notes -> accounting reversals."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from beanie import Document
from sqlalchemy import delete

from core.audit import AuditLogDocument
from core.config import get_settings
from core.database import MongoManager, get_postgres_manager
from core.events import DomainEvent, EventBus, OutboxEvent, OutboxRelayWorker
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
from modules.credit_bills.services import CREDIT_BILL_ISSUED, CreditBillsService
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
    PurchaseVendorProjectionDocument,
)
from modules.purchasing.schemas import PurchaseOrderCreate, PurchaseOrderLineInput
from modules.purchasing.services import PurchasingService
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
)
from modules.sales.schemas import OrderCreate, OrderLineInput
from modules.sales.services import SalesService


@pytest.mark.integration
async def test_credit_bills_vendor_and_customer_reversals_and_refunds() -> None:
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
        ]
    )
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 33
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"cb-{uuid.uuid7().hex[:8]}", name="Credit Bills Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        po_svc = PurchasingService(pg)
        sales_svc = SalesService(pg)
        cb_svc = CreditBillsService(pg)
        acc = AccountingService(pg)

        # 1. Seed master data (product, vendor, customer)
        product = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"CB-{uuid.uuid7().hex[:6]}",
                name="Widget Pro",
                item_type="product",
                base_price=Decimal("200.00"),
            ),
            notify=False,
        )
        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"VEND-{uuid.uuid7().hex[:6]}",
                name="Vendor Corp",
                partner_type="vendor",
            ),
            notify=False,
        )
        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Customer Corp",
                partner_type="customer",
            ),
            notify=False,
        )
        await worker.process_once()

        # 2. Create & bill a PO ($200) and invoice a SO ($200)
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
                        unit_cost=Decimal("200.00"),
                    )
                ],
            ),
        )
        await po_svc.receive_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        await po_svc.bill_order(tenant_id=tenant_id, order_id=po.id, notify=False)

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

        # Both source documents synced into credit_bills Mongo projections
        sources = {s.doc_number for s in await cb_svc.list_source_docs(tenant_id)}
        assert {po_num, so_num}.issubset(sources)

        # 3. Vendor Credit Bill ($50) reduces AP (2000) and Expense (5000) from $200 to $150
        vcb_num = f"VCB-{uuid.uuid7().hex[:6].upper()}"
        vcb = await cb_svc.create_bill(
            tenant_id=tenant_id,
            data=CreditBillCreate(
                credit_number=vcb_num,
                bill_type="vendor_credit",
                partner_id=vendor.id,
                partner_code=vendor.code,
                partner_name=vendor.name,
                reference_doc=po_num,
                reason="Damaged box rebate",
                amount=Decimal("50.00"),
                tags=["rebate"],
            ),
        )
        await cb_svc.issue_bill(tenant_id=tenant_id, bill_id=vcb.id, notify=False)

        # 4. Customer Credit Note ($30) reduces AR (1200) and Revenue (4000) from $200 to $170
        ccn_num = f"CCN-{uuid.uuid7().hex[:6].upper()}"
        ccn = await cb_svc.create_bill(
            tenant_id=tenant_id,
            data=CreditBillCreate(
                credit_number=ccn_num,
                bill_type="customer_credit",
                partner_id=customer.id,
                partner_code=customer.code,
                partner_name=customer.name,
                reference_doc=so_num,
                reason="Loyalty discount",
                amount=Decimal("30.00"),
            ),
        )
        await cb_svc.issue_bill(tenant_id=tenant_id, bill_id=ccn.id, notify=False)
        await worker.process_once()

        tb = {r.code: r for r in await acc.get_trial_balance(tenant_id)}
        assert tb["5000"].net_balance == Decimal("150.00")  # $200 - $50
        assert tb["2000"].net_balance == Decimal("-150.00")  # AP owed reduced to $150
        assert tb["1200"].net_balance == Decimal("170.00")  # AR owed reduced to $170
        assert tb["4000"].net_balance == Decimal("-170.00")  # Revenue reduced to $170

        # 5. Record cash refund on vendor credit ($50): DR Cash 1000 / CR AP 2000
        await cb_svc.refund_bill(tenant_id=tenant_id, bill_id=vcb.id, notify=False)
        await worker.process_once()
        tb_refund = {r.code: r for r in await acc.get_trial_balance(tenant_id)}
        assert tb_refund["1000"].net_balance == Decimal("50.00")
        assert tb_refund["2000"].net_balance == Decimal("-200.00")

        # 6. Idempotency check on issued credit event
        replay = DomainEvent(
            event_type=CREDIT_BILL_ISSUED,
            aggregate_type="credit_bill",
            aggregate_id=vcb.id,
            tenant_id=tenant_id,
            payload={
                "credit_number": vcb_num,
                "bill_type": "vendor_credit",
                "tenant_id": str(tenant_id),
                "total_amount": "50.00",
            },
        )
        assert await acc.post_credit_bill_issued_journal(replay, notify=False) is None

        audits = await AuditLogDocument.find({"tenant_id": tenant_id}).to_list()
        assert {"master_data", "credit_bills", "accounting"}.issubset({a.module for a in audits})
    finally:
        if tenant_id is not None:
            await ItemAttributesDocument.find({"tenant_id": tenant_id}).delete()
            await PartnerProfileDocument.find({"tenant_id": tenant_id}).delete()
            await CatalogItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PartnerLedgerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesCustomerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesOrderDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await CrmActivityTimelineDocument.find({"tenant_id": tenant_id}).delete()
            await CrmPartnerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await CrmOrderProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await StockItemMetaDocument.find({"tenant_id": tenant_id}).delete()
            await ExpenseReceiptDocument.find({"tenant_id": tenant_id}).delete()
            await ExpenseVendorProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PurchaseItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PurchaseVendorProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PurchaseOrderDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await CreditBillDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await CreditBillPartnerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await CreditBillSourceProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
