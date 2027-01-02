"""End-to-end integration test: master_data -> outbox -> accounting -> trial balance."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from beanie import Document
from sqlalchemy import delete, select

from core.audit import AuditLogDocument
from core.config import get_settings
from core.database import MongoManager, PostgresManager
from core.events import EventBus, OutboxEvent, OutboxRelayWorker
from core.kernel import ModuleRegistry
from core.tenant import Tenant
from modules.accounting.models_mongo import (
    CatalogItemProjectionDocument,
    PartnerLedgerProjectionDocument,
)
from modules.accounting.models_pg import JournalEntry
from modules.accounting.schemas import JournalEntryCreate, JournalLineInput
from modules.accounting.services import JOURNAL_POSTED, AccountingService
from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.schemas import ItemCreate, PartnerCreate
from modules.master_data.services import MasterDataService


@pytest.mark.integration
async def test_master_data_to_accounting_event_workflow() -> None:
    settings = get_settings()
    pg = PostgresManager(settings)
    pg.init()
    mongo = MongoManager(settings)
    registry = ModuleRegistry()
    registry.discover_and_load(["master_data", "accounting"])

    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    bound = registry.bind_event_subscribers(bus, strict=True)
    assert bound == 11

    # Note: bind accounting's projection handlers to the test PG/Mongo via AccountingService
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_slug = f"e2e-{uuid.uuid7().hex[:8]}"
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=tenant_slug, name="E2E Phase 3 Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md_service = MasterDataService(pg)
        acc_service = AccountingService(pg)

        # 1. Create Master Data item + dynamic Mongo attributes + outbox event (notify=False
        #    so a live dev server listener doesn't race this isolated relay assertion).
        item = await md_service.create_item(
            tenant_id=tenant_id,
            data=ItemCreate(
                sku=f"SKU-{uuid.uuid7().hex[:6]}",
                name="Cloud Consulting Hour",
                item_type="service",
                base_price=Decimal("150.00"),
                attributes={"billable": True, "tier": "senior"},
                tags=["services"],
            ),
            notify=False,
        )
        assert item.id.version == 7
        assert item.attributes == {"billable": True, "tier": "senior"}

        partner = await md_service.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"VEND-{uuid.uuid7().hex[:6]}",
                name="Nordic Cloud Hosting",
                partner_type="vendor",
                email="billing@nordic.test",
                attributes={"payment_terms": "NET30"},
                tags=["infra"],
            ),
            notify=False,
        )

        # 2. Relay outbox events through EventBus -> Accounting event handlers -> Mongo projections
        published, failed = await worker.process_once()
        assert published >= 2
        assert failed == 0

        item_projs = await acc_service.list_item_projections(tenant_id)
        assert any(p.item_id == item.id and p.default_account_code == "4100" for p in item_projs)

        partner_projs = await acc_service.list_partner_projections(tenant_id)
        assert any(
            p.partner_id == partner.id and p.default_control_account == "2000"
            for p in partner_projs
        )

        # 3. Seed default CoA & post balanced double-entry journal
        created_accounts = await acc_service.ensure_default_chart_of_accounts(tenant_id)
        assert created_accounts == 7

        journal = await acc_service.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=f"JE-{uuid.uuid7().hex[:6]}",
                description="Invoice for Cloud Consulting Hour",
                lines=[
                    JournalLineInput(account_code="1200", debit=Decimal("150.00")),
                    JournalLineInput(account_code="4100", credit=Decimal("150.00")),
                ],
            ),
            notify=False,
        )
        assert journal.total_debit == Decimal("150.00")
        assert journal.total_credit == Decimal("150.00")

        # 4. Verify trial balance totals match
        tb = await acc_service.get_trial_balance(tenant_id)
        total_dr = sum((r.total_debit for r in tb), Decimal("0.00"))
        total_cr = sum((r.total_credit for r in tb), Decimal("0.00"))
        assert total_dr == Decimal("150.00")
        assert total_cr == Decimal("150.00")

        # 5. Confirm accounting.journal.posted outbox event was enqueued
        async with pg.session() as session:
            ev = (
                await session.execute(
                    select(OutboxEvent).where(
                        OutboxEvent.tenant_id == tenant_id,
                        OutboxEvent.event_type == JOURNAL_POSTED,
                    )
                )
            ).scalar_one_or_none()
            assert ev is not None
            assert ev.aggregate_id == journal.id

        # 6. Confirm MongoDB audit snapshots recorded for master_data & accounting
        audits = await AuditLogDocument.find({"tenant_id": tenant_id}).to_list()
        actions = {a.action for a in audits}
        assert {"item.created", "partner.created", "journal.posted"}.issubset(actions)
    finally:
        if tenant_id is not None:
            await ItemAttributesDocument.find({"tenant_id": tenant_id}).delete()
            await PartnerProfileDocument.find({"tenant_id": tenant_id}).delete()
            await CatalogItemProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await PartnerLedgerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
