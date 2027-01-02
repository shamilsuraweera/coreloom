"""Integration test: master_data -> expenses (approve/reject/pay) -> accounting GL."""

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
from modules.expenses.schemas import ExpenseCreate, ExpensePayInput, ExpenseRejectInput
from modules.expenses.services import EXPENSE_APPROVED, ExpensesService
from modules.inventory.models_mongo import StockItemMetaDocument
from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.schemas import PartnerCreate
from modules.master_data.services import MasterDataService
from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
)


@pytest.mark.integration
async def test_expenses_full_lifecycle_and_accounting_ap_cash_cycle() -> None:
    settings = get_settings()
    pg = get_postgres_manager()
    pg.init()
    mongo = MongoManager(settings)
    registry = ModuleRegistry()
    registry.discover_and_load(
        ["master_data", "accounting", "sales", "crm", "inventory", "expenses"]
    )
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 24
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"exp-{uuid.uuid7().hex[:8]}", name="Expenses Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        exp_svc = ExpensesService(pg)
        acc = AccountingService(pg)

        # 1. Create vendor + customer in Master Data -> expenses syncs vendor only
        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"VEND-{uuid.uuid7().hex[:6]}",
                name="CloudHost Inc",
                partner_type="vendor",
            ),
            notify=False,
        )
        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"CUST-{uuid.uuid7().hex[:6]}",
                name="Should Skip Customer",
                partner_type="customer",
            ),
            notify=False,
        )
        pub, fail = await worker.process_once()
        assert pub >= 2
        assert fail == 0

        synced_vendors = await exp_svc.list_vendor_options(tenant_id)
        assert {v.partner_id for v in synced_vendors} == {vendor.id}
        assert customer.id not in {v.partner_id for v in synced_vendors}

        # 2. Seed default expense categories
        created_cats = await exp_svc.ensure_default_categories(tenant_id)
        assert created_cats == 6
        cats = {c.code: c for c in await exp_svc.list_categories(tenant_id)}
        software_cat = cats["SOFTWARE"]

        # 3. Test draft -> submit -> reject flow
        rej_num = f"REJ-{uuid.uuid7().hex[:6].upper()}"
        rej_exp = await exp_svc.create_expense(
            tenant_id=tenant_id,
            data=ExpenseCreate(
                expense_number=rej_num,
                category_id=software_cat.id,
                description="Unapproved seat",
                amount=Decimal("50.00"),
            ),
        )
        await exp_svc.submit_expense(tenant_id=tenant_id, expense_id=rej_exp.id)
        rejected = await exp_svc.reject_expense(
            tenant_id=tenant_id,
            expense_id=rej_exp.id,
            data=ExpenseRejectInput(reason="Missing manager sign-off"),
        )
        assert rejected.status == "rejected"
        assert rejected.rejection_reason == "Missing manager sign-off"

        # 4. Full happy path: draft -> submit -> approve (posts AP) -> pay (clears AP vs Cash)
        exp_num = f"SAAS-{uuid.uuid7().hex[:6].upper()}"
        expense = await exp_svc.create_expense(
            tenant_id=tenant_id,
            data=ExpenseCreate(
                expense_number=exp_num,
                category_id=software_cat.id,
                description="Annual hosting renewal",
                amount=Decimal("200.00"),
                tax_amount=Decimal("20.00"),
                payment_method="bank_transfer",
                vendor_id=vendor.id,
                vendor_code=vendor.code,
                vendor_name=vendor.name,
                receipt_reference="INV-CLOUD-99",
                tags=["infra", "annual"],
            ),
        )
        assert expense.total_amount == Decimal("220.00")
        assert expense.receipt_reference == "INV-CLOUD-99"
        assert expense.tags == ["infra", "annual"]

        await exp_svc.submit_expense(tenant_id=tenant_id, expense_id=expense.id)
        approved = await exp_svc.approve_expense(
            tenant_id=tenant_id, expense_id=expense.id, notify=False
        )
        assert approved.status == "approved"

        # Relay expenses.expense.approved -> accounting posts EXP-* (DR 5000, CR 2000)
        pub2, fail2 = await worker.process_once()
        assert pub2 >= 1
        assert fail2 == 0

        tb_after_approve = {row.code: row for row in await acc.get_trial_balance(tenant_id)}
        assert tb_after_approve["5000"].total_debit == Decimal("220.00")
        assert tb_after_approve["2000"].total_credit == Decimal("220.00")

        # Mark paid -> relay expenses.expense.paid -> accounting posts EPAY-* (DR 2000, CR 1000)
        paid = await exp_svc.pay_expense(
            tenant_id=tenant_id,
            expense_id=expense.id,
            data=ExpensePayInput(payment_reference="WIRE-778"),
            notify=False,
        )
        assert paid.status == "paid"

        pub3, fail3 = await worker.process_once()
        assert pub3 >= 1
        assert fail3 == 0

        tb_after_pay = {row.code: row for row in await acc.get_trial_balance(tenant_id)}
        assert tb_after_pay["5000"].net_balance == Decimal("220.00")  # Expense DR
        assert tb_after_pay["2000"].net_balance == Decimal("0.00")  # AP cleared!
        assert tb_after_pay["1000"].net_balance == Decimal("-220.00")  # Cash CR

        # Idempotent replay of approved event must NOT double-post
        replay = DomainEvent(
            event_type=EXPENSE_APPROVED,
            aggregate_type="expense",
            aggregate_id=expense.id,
            tenant_id=tenant_id,
            payload={
                "expense_number": exp_num,
                "tenant_id": str(tenant_id),
                "total_amount": "220.00",
                "gl_account_code": "5000",
            },
        )
        assert await acc.post_expense_approved_journal(replay, notify=False) is None

        # Summary excludes rejected expenses from category totals
        summary = await exp_svc.get_summary(tenant_id)
        assert summary.paid_total == Decimal("220.00")
        assert summary.rejected_total == Decimal("50.00")
        assert summary.total_count == 1

        # Audit entries captured across master_data, expenses, and accounting
        audits = await AuditLogDocument.find({"tenant_id": tenant_id}).to_list()
        assert {"master_data", "expenses", "accounting"}.issubset({a.module for a in audits})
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
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
