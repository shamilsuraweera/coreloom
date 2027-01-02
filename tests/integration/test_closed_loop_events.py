"""Integration test verifying closed-loop events (crm.lead.won & inventory low-stock alerts)."""

from __future__ import annotations

import uuid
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
from modules.crm.schemas import LeadCreate, LeadStageUpdate
from modules.crm.services import CrmService
from modules.expenses.models_mongo import (
    ExpenseReceiptDocument,
    ExpenseVendorProjectionDocument,
)
from modules.inventory.models_mongo import StockItemMetaDocument
from modules.inventory.schemas import StockAdjustInput, StockReceiveInput
from modules.inventory.services import InventoryService
from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.schemas import ItemCreate
from modules.master_data.services import MasterDataService
from modules.purchasing.models_mongo import (
    PurchaseItemProjectionDocument,
    PurchaseOrderDetailsDocument,
    PurchaseReorderAlertDocument,
    PurchaseVendorProjectionDocument,
)
from modules.purchasing.services import PurchasingService
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
    SalesWonDealDocument,
)
from modules.sales.services import SalesService


@pytest.mark.integration
async def test_closed_loop_crm_won_and_inventory_reorder_alerts() -> None:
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
    assert registry.bind_event_subscribers(bus, strict=True) == 28
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"loop-{uuid.uuid7().hex[:8]}", name="Closed Loop Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        crm = CrmService(pg)
        md = MasterDataService(pg)
        sales = SalesService(pg)
        inv = InventoryService(pg)
        po = PurchasingService(pg)

        # 1. Unlinked CRM lead marked 'won' -> auto-creates customer in master_data
        #    AND queues deal in sales Won CRM Deals!
        lead_num = f"L-{uuid.uuid7().hex[:6].upper()}"
        lead = await crm.create_lead(
            tenant_id=tenant_id,
            data=LeadCreate(
                lead_number=lead_num,
                company_name="Future Horizon Co",
                contact_name="Sam Lee",
                expected_value=Decimal("1250.00"),
            ),
        )
        await crm.update_stage(
            tenant_id=tenant_id,
            lead_id=lead.id,
            data=LeadStageUpdate(stage="won"),
            notify=False,
        )
        await worker.process_once()

        partners = await md.list_partners(tenant_id)
        assert any(p.code == f"C-{lead_num}" and p.partner_type == "customer" for p in partners)

        won_deals = await sales.list_won_deals(tenant_id)
        assert any(d["lead_number"] == lead_num for d in won_deals)

        # 2. Low-stock deduction creates open reorder alert in purchasing;
        #    restocking above reorder_level auto-resolves it!
        item = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"LOOP-{uuid.uuid7().hex[:6]}",
                name="Sensor Pack",
                item_type="product",
                base_price=Decimal("25.00"),
            ),
            notify=False,
        )
        await worker.process_once()

        await inv.receive_stock(
            tenant_id=tenant_id,
            item_id=item.id,
            data=StockReceiveInput(quantity=Decimal("10.00")),
            notify=False,
        )
        await inv.adjust_stock(
            tenant_id=tenant_id,
            item_id=item.id,
            data=StockAdjustInput(
                quantity_delta=Decimal("-6.00"),
                reorder_level=Decimal("5.00"),
            ),
            notify=False,
        )
        # Drop below reorder level via negative adjustment after reorder_level saved
        await inv.adjust_stock(
            tenant_id=tenant_id,
            item_id=item.id,
            data=StockAdjustInput(quantity_delta=Decimal("-1.00")),
            notify=False,
        )
        await worker.process_once()

        open_alerts = await po.list_reorder_alerts(tenant_id, include_resolved=False)
        assert any(a["sku"] == item.sku and a["status"] == "open" for a in open_alerts)

        # Restock above reorder level (3 + 10 = 13 > 5) -> alert auto-resolves
        await inv.receive_stock(
            tenant_id=tenant_id,
            item_id=item.id,
            data=StockReceiveInput(quantity=Decimal("10.00")),
            notify=False,
        )
        await worker.process_once()

        still_open = await po.list_reorder_alerts(tenant_id, include_resolved=False)
        assert not any(a["sku"] == item.sku for a in still_open)
        all_alerts = await po.list_reorder_alerts(tenant_id, include_resolved=True)
        assert any(a["sku"] == item.sku and a["status"] == "resolved" for a in all_alerts)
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
