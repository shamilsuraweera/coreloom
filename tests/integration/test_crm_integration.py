"""Integration test: master_data -> crm -> sales.order.invoiced -> crm timeline & revenue."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from beanie import Document
from sqlalchemy import delete, select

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
from modules.crm.models_mongo import (
    CrmActivityTimelineDocument,
    CrmOrderProjectionDocument,
    CrmPartnerProjectionDocument,
)
from modules.crm.schemas import ActivityCreate, LeadCreate, LeadStageUpdate
from modules.crm.services import LEAD_WON, CrmService
from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.schemas import ItemCreate, PartnerCreate
from modules.master_data.services import MasterDataService
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
)
from modules.sales.schemas import OrderCreate, OrderLineInput
from modules.sales.services import SalesService


@pytest.mark.integration
async def test_crm_lead_timeline_won_event_and_sales_revenue_sync() -> None:
    settings = get_settings()
    pg = get_postgres_manager()
    pg.init()
    mongo = MongoManager(settings)
    registry = ModuleRegistry()
    registry.discover_and_load(["master_data", "accounting", "sales", "crm"])
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 14
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"crm-{uuid.uuid7().hex[:8]}", name="CRM Integration Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        crm = CrmService(pg)
        sales = SalesService(pg)

        # 1. Create customer, vendor, and item in Master Data
        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Apex BioLabs",
                partner_type="customer",
            ),
            notify=False,
        )
        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"VEND-{uuid.uuid7().hex[:6]}",
                name="Glassware Supply",
                partner_type="vendor",
            ),
            notify=False,
        )
        item = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"LAB-{uuid.uuid7().hex[:6]}",
                name="Annual Analytics License",
                item_type="service",
                base_price=Decimal("3000.00"),
            ),
            notify=False,
        )

        pub, fail = await worker.process_once()
        assert pub >= 3
        assert fail == 0

        crm_partners = await crm.list_partner_projections(tenant_id)
        assert {p.partner_id for p in crm_partners} == {customer.id}
        assert vendor.id not in {p.partner_id for p in crm_partners}

        # 2. Create CRM lead linked to synced customer + initial note
        lead = await crm.create_lead(
            tenant_id=tenant_id,
            data=LeadCreate(
                lead_number=f"LEAD-{uuid.uuid7().hex[:6].upper()}",
                company_name=customer.name,
                contact_name="Dr. Elena Brooks",
                email="elena@apexbio.test",
                source="referral",
                expected_value=Decimal("3000.00"),
                partner_id=customer.id,
                partner_code=customer.code,
                initial_note="Intro call scheduled",
            ),
        )
        assert lead.activity_count == 1

        # 3. Log call activity + advance stage to 'won' (emits crm.lead.won)
        entries = await crm.add_activity(
            tenant_id=tenant_id,
            lead_id=lead.id,
            data=ActivityCreate(activity_type="call", summary="Confirmed annual budget"),
        )
        assert len(entries) == 2

        won = await crm.update_stage(
            tenant_id=tenant_id,
            lead_id=lead.id,
            data=LeadStageUpdate(stage="won", note="Signed MSA"),
            notify=False,
        )
        assert won.stage == "won"
        assert won.activity_count == 3

        async with pg.session() as session:
            won_event = (
                await session.execute(
                    select(OutboxEvent).where(
                        OutboxEvent.tenant_id == tenant_id,
                        OutboxEvent.event_type == LEAD_WON,
                        OutboxEvent.aggregate_id == lead.id,
                    )
                )
            ).scalar_one_or_none()
            assert won_event is not None

        # 4. Invoice a sales order for the customer -> CRM records revenue & timeline entry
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
                        item_id=item.id,
                        sku=item.sku,
                        item_name=item.name,
                        item_type="service",
                        quantity=Decimal("1.00"),
                        unit_price=Decimal("3000.00"),
                    )
                ],
            ),
        )
        await sales.invoice_order(tenant_id=tenant_id, order_id=order.id, notify=False)

        pub2, fail2 = await worker.process_once()
        assert pub2 >= 1
        assert fail2 == 0

        synced_orders = await crm.list_order_projections(tenant_id)
        assert any(
            o.order_number == order_number and o.total_amount == "3000.00" for o in synced_orders
        )

        timeline = await crm.get_timeline(tenant_id, lead.id)
        assert any(e.activity_type == "sale_invoiced" for e in timeline)

        audits = await AuditLogDocument.find({"tenant_id": tenant_id}).to_list()
        assert {"master_data", "crm", "sales"}.issubset({a.module for a in audits})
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
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
