"""Integration test: Sales customer payment (DR Cash/CR AR) & PO vendor payment (DR AP/CR Cash)."""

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
from modules.purchasing.services import PO_PAID, PurchasingService
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
    SalesWonDealDocument,
)
from modules.sales.schemas import OrderCreate, OrderLineInput
from modules.sales.services import ORDER_PAID, SalesService


@pytest.mark.integration
async def test_sales_and_purchasing_cash_settlement_clears_ar_and_ap() -> None:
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
    assert registry.bind_event_subscribers(bus, strict=True) == 30
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"pay-{uuid.uuid7().hex[:8]}", name="Cash Settlement Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        sales = SalesService(pg)
        po_svc = PurchasingService(pg)
        acc = AccountingService(pg)

        product = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"PAY-{uuid.uuid7().hex[:6]}",
                name="Router Kit",
                item_type="product",
                base_price=Decimal("300.00"),
            ),
            notify=False,
        )
        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Buyer Co",
                partner_type="customer",
            ),
            notify=False,
        )
        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"VEND-{uuid.uuid7().hex[:6]}",
                name="Maker Co",
                partner_type="vendor",
            ),
            notify=False,
        )
        await worker.process_once()

        # 1. Sales order $300 -> invoice -> receive payment (AR cleared to $0, Cash +$300)
        so_num = f"SO-{uuid.uuid7().hex[:6].upper()}"
        so = await sales.create_order(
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
                        unit_price=Decimal("300.00"),
                    )
                ],
            ),
        )
        await sales.invoice_order(tenant_id=tenant_id, order_id=so.id, notify=False)
        paid_so = await sales.mark_order_paid(tenant_id=tenant_id, order_id=so.id, notify=False)
        assert paid_so.status == "paid"
        assert paid_so.paid_at is not None

        # 2. Purchase order $180 -> receive -> bill -> pay vendor (AP cleared to $0, Cash -$180)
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
                        unit_cost=Decimal("180.00"),
                    )
                ],
            ),
        )
        await po_svc.receive_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        await po_svc.bill_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        paid_po = await po_svc.pay_order(tenant_id=tenant_id, order_id=po.id, notify=False)
        assert paid_po.status == "paid"
        assert paid_po.paid_at is not None

        pub, fail = await worker.process_once()
        assert pub >= 4
        assert fail == 0

        tb = {r.code: r for r in await acc.get_trial_balance(tenant_id)}
        assert tb["1200"].net_balance == Decimal("0.00")  # AR cleared!
        assert tb["2000"].net_balance == Decimal("0.00")  # AP cleared!
        assert tb["1000"].net_balance == Decimal("120.00")  # $300 in - $180 out = $120 profit cash
        assert tb["4000"].net_balance == Decimal("-300.00")  # Revenue
        assert tb["5000"].net_balance == Decimal("180.00")  # Cost / Expense

        # Idempotent replays do not double-post
        assert (
            await acc.post_sales_payment_journal(
                DomainEvent(
                    event_type=ORDER_PAID,
                    aggregate_type="sales_order",
                    aggregate_id=so.id,
                    tenant_id=tenant_id,
                    payload={
                        "order_number": so_num,
                        "tenant_id": str(tenant_id),
                        "total_amount": "300.00",
                    },
                ),
                notify=False,
            )
            is None
        )
        assert (
            await acc.post_purchase_payment_journal(
                DomainEvent(
                    event_type=PO_PAID,
                    aggregate_type="purchase_order",
                    aggregate_id=po.id,
                    tenant_id=tenant_id,
                    payload={
                        "po_number": po_num,
                        "tenant_id": str(tenant_id),
                        "total_amount": "180.00",
                    },
                ),
                notify=False,
            )
            is None
        )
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
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
