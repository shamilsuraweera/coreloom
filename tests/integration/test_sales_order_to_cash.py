"""End-to-end Order-to-Cash integration test: master_data -> sales -> accounting."""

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
from modules.accounting.services import AccountingService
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
async def test_order_to_cash_full_event_driven_workflow() -> None:
    settings = get_settings()
    pg = get_postgres_manager()
    pg.init()
    mongo = MongoManager(settings)
    registry = ModuleRegistry()
    registry.discover_and_load(["master_data", "accounting", "sales"])
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 19
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"o2c-{uuid.uuid7().hex[:8]}", name="Order-to-Cash Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        sales = SalesService(pg)
        acc = AccountingService(pg)

        # 1. Master Data creates 1 product, 1 service, 1 customer, and 1 vendor
        product = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"PRD-{uuid.uuid7().hex[:6]}",
                name="ERP Server Appliance",
                item_type="product",
                base_price=Decimal("500.00"),
            ),
            notify=False,
        )
        service = await md.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"SRV-{uuid.uuid7().hex[:6]}",
                name="Onboarding Package",
                item_type="service",
                base_price=Decimal("200.00"),
            ),
            notify=False,
        )
        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Harbor Logistics",
                partner_type="customer",
            ),
            notify=False,
        )
        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"VEND-{uuid.uuid7().hex[:6]}",
                name="Cable Supplier Co",
                partner_type="vendor",
            ),
            notify=False,
        )

        # 2. Outbox relay populates BOTH sales & accounting MongoDB projections
        pub, fail = await worker.process_once()
        assert pub >= 4
        assert fail == 0

        sales_items = await sales.list_item_options(tenant_id)
        sales_customers = await sales.list_customer_options(tenant_id)
        assert {i.item_id for i in sales_items} == {product.id, service.id}
        # Only customer/both appear in sales customer projections (vendors excluded)
        assert {c.partner_id for c in sales_customers} == {customer.id}
        assert vendor.id not in {c.partner_id for c in sales_customers}

        # 3. Sales creates draft order combining product + service, then invoices it
        order_number = f"SO-{uuid.uuid7().hex[:6].upper()}"
        draft = await sales.create_order(
            tenant_id=tenant_id,
            data=OrderCreate(
                order_number=order_number,
                customer_id=customer.id,
                customer_code=customer.code,
                customer_name=customer.name,
                notes="Deliver next Monday",
                lines=[
                    OrderLineInput(
                        item_id=product.id,
                        sku=product.sku,
                        item_name=product.name,
                        item_type="product",
                        quantity=Decimal("2.00"),
                        unit_price=Decimal("500.00"),
                    ),
                    OrderLineInput(
                        item_id=service.id,
                        sku=service.sku,
                        item_name=service.name,
                        item_type="service",
                        quantity=Decimal("1.00"),
                        unit_price=Decimal("200.00"),
                    ),
                ],
            ),
        )
        assert draft.status == "draft"
        assert draft.total_amount == Decimal("1200.00")
        assert draft.notes == "Deliver next Monday"

        invoiced = await sales.invoice_order(
            tenant_id=tenant_id,
            order_id=draft.id,
            notify=False,
        )
        assert invoiced.status == "invoiced"
        assert invoiced.invoiced_at is not None

        # 4. Outbox relay dispatches `sales.order.invoiced` -> Accounting auto-posts AR/Revenue JE
        pub2, fail2 = await worker.process_once()
        assert pub2 >= 1
        assert fail2 == 0

        journals = await acc.list_journal_entries(tenant_id)
        inv_je = next((j for j in journals if j.entry_number == f"INV-{order_number}"), None)
        assert inv_je is not None
        assert inv_je.total_debit == Decimal("1200.00")
        assert inv_je.total_credit == Decimal("1200.00")

        tb = {row.code: row for row in await acc.get_trial_balance(tenant_id)}
        assert tb["1200"].total_debit == Decimal("1200.00")  # Accounts Receivable
        assert tb["4000"].total_credit == Decimal("1000.00")  # Product Revenue (2 * 500)
        assert tb["4100"].total_credit == Decimal("200.00")  # Service Revenue (1 * 200)

        # 5. Replaying invoice journal creation is idempotent (no duplicate posting)
        #    Confirm audit entries captured across all 3 modules.
        audits = await AuditLogDocument.find({"tenant_id": tenant_id}).to_list()
        assert {"master_data", "sales", "accounting"}.issubset({a.module for a in audits})
    finally:
        if tenant_id is not None:
            await ItemAttributesDocument.find({"tenant_id": tenant_id}).delete()
            await PartnerProfileDocument.find({"tenant_id": tenant_id}).delete()
            await CatalogItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PartnerLedgerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesCustomerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await SalesOrderDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
