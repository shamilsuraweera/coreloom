"""Integration test: Procure-to-Pay (master_data -> purchasing -> inventory & accounting)."""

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
from modules.inventory.services import InventoryService
from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.schemas import ItemCreate, PartnerCreate
from modules.master_data.services import MasterDataService
from modules.purchasing.models_mongo import (
    PurchaseItemProjectionDocument,
    PurchaseOrderDetailsDocument,
    PurchaseVendorProjectionDocument,
)
from modules.purchasing.schemas import PurchaseOrderCreate, PurchaseOrderLineInput
from modules.purchasing.services import PO_BILLED, PO_RECEIVED, PurchasingService
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
)


@pytest.mark.integration
async def test_procure_to_pay_full_event_driven_workflow() -> None:
    settings = get_settings()
    pg = get_postgres_manager()
    pg.init()
    mongo = MongoManager(settings)
    registry = ModuleRegistry()
    registry.discover_and_load(
        ["master_data", "accounting", "sales", "crm", "inventory", "expenses", "purchasing"]
    )
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 24
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"p2p-{uuid.uuid7().hex[:8]}", name="Procure-to-Pay Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        po_svc = PurchasingService(pg)
        inv = InventoryService(pg)
        acc = AccountingService(pg)

        # 1. Create product, vendor, and customer in Master Data
        product = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"RAW-{uuid.uuid7().hex[:6]}",
                name="Steel Frame",
                item_type="product",
                base_price=Decimal("40.00"),
            ),
            notify=False,
        )
        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"SUP-{uuid.uuid7().hex[:6]}",
                name="SteelWorks Ltd",
                partner_type="vendor",
            ),
            notify=False,
        )
        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Excluded Customer",
                partner_type="customer",
            ),
            notify=False,
        )

        pub, fail = await worker.process_once()
        assert pub >= 3
        assert fail == 0

        po_vendors = await po_svc.list_vendor_options(tenant_id)
        po_items = await po_svc.list_item_options(tenant_id)
        assert {v.partner_id for v in po_vendors} == {vendor.id}
        assert customer.id not in {v.partner_id for v in po_vendors}
        assert {i.item_id for i in po_items} == {product.id}

        # 2. Create draft PO for 5 units x $40.00 = $200.00
        po_num = f"PO-{uuid.uuid7().hex[:6].upper()}"
        draft = await po_svc.create_order(
            tenant_id=tenant_id,
            data=PurchaseOrderCreate(
                po_number=po_num,
                vendor_id=vendor.id,
                vendor_code=vendor.code,
                vendor_name=vendor.name,
                notes="Deliver to dock B",
                lines=[
                    PurchaseOrderLineInput(
                        item_id=product.id,
                        sku=product.sku,
                        item_name=product.name,
                        item_type="product",
                        quantity=Decimal("5.00"),
                        unit_cost=Decimal("40.00"),
                    )
                ],
            ),
        )
        assert draft.total_amount == Decimal("200.00")
        assert draft.notes == "Deliver to dock B"

        # 3. Receive goods -> purchasing.order.received -> inventory adds +5 stock
        received = await po_svc.receive_order(tenant_id=tenant_id, order_id=draft.id, notify=False)
        assert received.status == "received"

        pub2, fail2 = await worker.process_once()
        assert pub2 >= 1
        assert fail2 == 0

        stock = (await inv.list_items(tenant_id))[0]
        assert stock.on_hand == Decimal("5.00")
        moves = await inv.list_movements(tenant_id)
        assert any(
            m.movement_type == "receipt"
            and m.reference == po_num
            and m.quantity_delta == Decimal("5.00")
            for m in moves
        )

        # Idempotent replay of receipt event does NOT double-receive stock
        await inv.handle_purchase_receipt(
            DomainEvent(
                event_type=PO_RECEIVED,
                aggregate_type="purchase_order",
                aggregate_id=draft.id,
                tenant_id=tenant_id,
                payload={
                    "po_number": po_num,
                    "tenant_id": str(tenant_id),
                    "lines": [
                        {
                            "item_id": str(product.id),
                            "item_type": "product",
                            "quantity": "5.00",
                        }
                    ],
                },
            ),
            notify=False,
        )
        assert (await inv.list_items(tenant_id))[0].on_hand == Decimal("5.00")

        # 4. Bill PO -> purchasing.order.billed -> accounting posts PBILL-* (DR 5000, CR 2000)
        billed = await po_svc.bill_order(tenant_id=tenant_id, order_id=draft.id, notify=False)
        assert billed.status == "billed"

        pub3, fail3 = await worker.process_once()
        assert pub3 >= 1
        assert fail3 == 0

        tb = {row.code: row for row in await acc.get_trial_balance(tenant_id)}
        assert tb["5000"].total_debit == Decimal("200.00")
        assert tb["2000"].total_credit == Decimal("200.00")

        # Idempotent replay of bill event does NOT double-post journal
        replay_bill = DomainEvent(
            event_type=PO_BILLED,
            aggregate_type="purchase_order",
            aggregate_id=draft.id,
            tenant_id=tenant_id,
            payload={
                "po_number": po_num,
                "tenant_id": str(tenant_id),
                "total_amount": "200.00",
            },
        )
        assert await acc.post_purchase_bill_journal(replay_bill, notify=False) is None

        audits = await AuditLogDocument.find({"tenant_id": tenant_id}).to_list()
        assert {"master_data", "purchasing", "accounting"}.issubset({a.module for a in audits})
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
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
