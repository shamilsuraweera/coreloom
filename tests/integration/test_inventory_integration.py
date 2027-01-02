"""Integration test: master_data -> inventory -> sales.order.invoiced -> stock deduction."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from beanie import Document
from sqlalchemy import delete, select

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
from modules.crm.models_mongo import (
    CrmActivityTimelineDocument,
    CrmOrderProjectionDocument,
    CrmPartnerProjectionDocument,
)
from modules.inventory.models_mongo import StockItemMetaDocument
from modules.inventory.schemas import StockAdjustInput, StockReceiveInput
from modules.inventory.services import STOCK_LOW, InventoryService
from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.schemas import ItemCreate, PartnerCreate
from modules.master_data.services import MasterDataService
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
)
from modules.sales.schemas import OrderCreate, OrderLineInput
from modules.sales.services import ORDER_INVOICED, SalesService


@pytest.mark.integration
async def test_inventory_tracks_products_deducts_on_sale_and_emits_low_stock() -> None:
    settings = get_settings()
    pg = get_postgres_manager()
    pg.init()
    mongo = MongoManager(settings)
    registry = ModuleRegistry()
    registry.discover_and_load(["master_data", "accounting", "sales", "crm", "inventory"])
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 15
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"inv-{uuid.uuid7().hex[:8]}", name="Inventory Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        inv = InventoryService(pg)
        sales = SalesService(pg)

        # 1. Create 1 product, 1 service, and 1 customer
        product = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"BOX-{uuid.uuid7().hex[:6]}",
                name="Barcode Scanner",
                item_type="product",
                unit_of_measure="pcs",
                base_price=Decimal("80.00"),
            ),
            notify=False,
        )
        service = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"INS-{uuid.uuid7().hex[:6]}",
                name="Setup Service",
                item_type="service",
                base_price=Decimal("120.00"),
            ),
            notify=False,
        )
        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Metro Retail",
                partner_type="customer",
            ),
            notify=False,
        )

        pub, fail = await worker.process_once()
        assert pub >= 3
        assert fail == 0

        # Product tracked with 0 balance; service excluded from inventory
        tracked = await inv.list_items(tenant_id)
        assert {t.item_id for t in tracked} == {product.id}
        assert service.id not in {t.item_id for t in tracked}

        # 2. Receive 10 units & set reorder level to 8 + warehouse/bin metadata in Mongo
        received = await inv.receive_stock(
            tenant_id=tenant_id,
            item_id=product.id,
            data=StockReceiveInput(quantity=Decimal("10.00"), reference="PO-100"),
            notify=False,
        )
        assert received.on_hand == Decimal("10.00")

        updated = await inv.adjust_stock(
            tenant_id=tenant_id,
            item_id=product.id,
            data=StockAdjustInput(
                reorder_level=Decimal("8.00"),
                warehouse="WH-NORTH",
                bin_location="B2-04",
            ),
            notify=False,
        )
        assert updated.warehouse == "WH-NORTH"
        assert updated.bin_location == "B2-04"
        assert updated.low_stock is False

        # 3. Create & invoice a sales order for 3 units of product + 1 service
        order_number = f"SO-{uuid.uuid7().hex[:6].upper()}"
        order = await sales.create_order(
            tenant_id=tenant_id,
            data=OrderCreate(
                order_number=order_number,
                customer_id=customer.id,
                customer_code=customer.code,
                customer_name=customer.name,
                lines=[
                    OrderLineInput(
                        item_id=product.id,
                        sku=product.sku,
                        item_name=product.name,
                        item_type="product",
                        quantity=Decimal("3.00"),
                        unit_price=Decimal("80.00"),
                    ),
                    OrderLineInput(
                        item_id=service.id,
                        sku=service.sku,
                        item_name=service.name,
                        item_type="service",
                        quantity=Decimal("1.00"),
                        unit_price=Decimal("120.00"),
                    ),
                ],
            ),
        )
        await sales.invoice_order(tenant_id=tenant_id, order_id=order.id, notify=False)

        pub2, fail2 = await worker.process_once()
        assert pub2 >= 1
        assert fail2 == 0

        # On hand: 10 - 3 = 7 (<= reorder level 8 -> low_stock=True!)
        after = (await inv.list_items(tenant_id))[0]
        assert after.on_hand == Decimal("7.00")
        assert after.low_stock is True

        moves = await inv.list_movements(tenant_id)
        assert any(
            m.movement_type == "sale_issue"
            and m.reference == order_number
            and m.quantity_delta == Decimal("-3.00")
            for m in moves
        )

        # Low stock outbox event emitted
        async with pg.session() as session:
            low_ev = (
                await session.execute(
                    select(OutboxEvent).where(
                        OutboxEvent.tenant_id == tenant_id,
                        OutboxEvent.event_type == STOCK_LOW,
                    )
                )
            ).scalar_one_or_none()
            assert low_ev is not None

        # 4. Idempotent replay of the same sales.order.invoiced event must NOT double-deduct
        replay_ev = DomainEvent(
            event_type=ORDER_INVOICED,
            aggregate_type="sales_order",
            aggregate_id=order.id,
            tenant_id=tenant_id,
            payload={
                "order_number": order_number,
                "tenant_id": str(tenant_id),
                "lines": [
                    {
                        "item_id": str(product.id),
                        "item_type": "product",
                        "quantity": "3.00",
                    }
                ],
            },
        )
        await inv.handle_sales_invoice(replay_ev, notify=False)
        still = (await inv.list_items(tenant_id))[0]
        assert still.on_hand == Decimal("7.00")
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
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
