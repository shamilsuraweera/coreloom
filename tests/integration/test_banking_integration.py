"""Integration test: banking CSV import, auto-match, fee/interest loop & reconciliation."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from beanie import Document
from sqlalchemy import delete

from core.audit import AuditLogDocument
from core.backfill import replay_outbox_events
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
from modules.banking.models_mongo import (
    BankAccountMetadataDocument,
    BankStatementImportDocument,
)
from modules.banking.schemas import (
    BankAccountCreate,
    BankAdjustmentCreate,
    ReconciliationSessionCreate,
)
from modules.banking.services import BankingService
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
from modules.customer_invoices.models_mongo import (
    CustomerInvoiceCustomerProjectionDocument,
    CustomerInvoiceDetailsDocument,
)
from modules.customer_invoices.schemas import CustomerInvoiceCreate, CustomerInvoicePaymentInput
from modules.customer_invoices.services import CustomerInvoicesService
from modules.expenses.models_mongo import (
    ExpenseReceiptDocument,
    ExpenseVendorProjectionDocument,
)
from modules.inventory.models_mongo import StockItemMetaDocument
from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.schemas import PartnerCreate
from modules.master_data.services import MasterDataService
from modules.purchasing.models_mongo import (
    PurchaseItemProjectionDocument,
    PurchaseOrderDetailsDocument,
    PurchaseReorderAlertDocument,
    PurchaseVendorProjectionDocument,
)
from modules.reporting.models_mongo import (
    AccountBalanceProjectionDocument,
    ProcessedJournalEventDocument,
)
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
async def test_banking_full_reconciliation_and_adjustment_closed_loop() -> None:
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
            "reporting",
            "customer_invoices",
            "banking",
        ]
    )
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 43
    worker = OutboxRelayWorker(pg, bus, settings)
    tenant_id: uuid.UUID | None = None

    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=f"bnk-{uuid.uuid7().hex[:8]}", name="Banking Test Co")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

        md = MasterDataService(pg)
        ci_svc = CustomerInvoicesService(pg)
        vb_svc = VendorBillsService(pg)
        bnk = BankingService(pg)
        acc = AccountingService(pg)

        bank = await bnk.create_account(
            tenant_id=tenant_id,
            data=BankAccountCreate(
                account_code="BNK-MAIN",
                name="Main Operating Account",
                institution="First Local Bank",
                account_number_last4="4321",
                gl_account_code="1000",
                opening_balance=Decimal("1000.00"),
                tags=["operating"],
            ),
        )

        customer = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"C-{uuid.uuid7().hex[:6]}", name="Acme Customer", partner_type="customer"
            ),
            notify=False,
        )
        vendor = await md.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=f"V-{uuid.uuid7().hex[:6]}", name="Supply Vendor", partner_type="vendor"
            ),
            notify=False,
        )
        await worker.process_once()

        # 1. Generate cash inflow (+$500) and outflow (-$200) via AR & AP modules
        inv_num = f"CINV-{uuid.uuid7().hex[:6].upper()}"
        inv = await ci_svc.create_invoice(
            tenant_id=tenant_id,
            data=CustomerInvoiceCreate(
                invoice_number=inv_num,
                customer_id=customer.id,
                customer_code=customer.code,
                customer_name=customer.name,
                amount=Decimal("500.00"),
            ),
        )
        await ci_svc.post_invoice(tenant_id=tenant_id, invoice_id=inv.id, notify=False)
        await ci_svc.record_payment(
            tenant_id=tenant_id,
            invoice_id=inv.id,
            data=CustomerInvoicePaymentInput(amount=Decimal("500.00")),
            notify=False,
        )

        vb_num = f"VB-{uuid.uuid7().hex[:6].upper()}"
        vb = await vb_svc.create_bill(
            tenant_id=tenant_id,
            data=VendorBillCreate(
                bill_number=vb_num,
                vendor_id=vendor.id,
                vendor_code=vendor.code,
                vendor_name=vendor.name,
                amount=Decimal("200.00"),
            ),
        )
        await vb_svc.post_bill(tenant_id=tenant_id, bill_id=vb.id, notify=False)
        await vb_svc.record_payment(
            tenant_id=tenant_id,
            bill_id=vb.id,
            data=VendorBillPaymentInput(amount=Decimal("200.00")),
            notify=False,
        )

        await worker.process_once()
        await replay_outbox_events(
            pg_manager=pg,
            event_bus=bus,
            tenant_id=tenant_id,
            event_type_prefix="accounting.journal.posted",
        )

        movs = await bnk.list_ledger_movements(tenant_id, "1000")
        assert sorted(m.amount for m in movs) == [Decimal("-200.00"), Decimal("500.00")]

        # 2. Import CSV with those 2 cash items + a bank fee (-$25) + interest (+$15)
        today = date.today().isoformat()
        csv_data = (
            "date,description,amount,external_ref\n"
            f"{today},Wire from Acme {inv_num},500.00,EXT-101\n"
            f"{today},ACH Supply Vendor {vb_num},-200.00,EXT-102\n"
            f"{today},Monthly Maintenance Fee,-25.00,EXT-103\n"
            f"{today},Checking Interest Earned,15.00,EXT-104\n"
        )
        imp1 = await bnk.import_statement_csv(
            tenant_id=tenant_id,
            bank_account_id=bank.id,
            filename="jan.csv",
            csv_content=csv_data,
        )
        assert imp1.imported_count == 4
        assert imp1.skipped_duplicates == 0

        # Re-importing the exact same CSV is 100% idempotent
        imp2 = await bnk.import_statement_csv(
            tenant_id=tenant_id,
            bank_account_id=bank.id,
            filename="jan.csv",
            csv_content=csv_data,
        )
        assert imp2.imported_count == 0
        assert imp2.skipped_duplicates == 4

        # 3. Auto-match matches the 2 existing cash journal movements
        match1 = await bnk.auto_match(tenant_id=tenant_id, bank_account_id=bank.id)
        assert match1.matched_count == 2

        lines = await bnk.list_statement_lines(tenant_id, bank.id)
        fee_line = next(ln for ln in lines if ln.external_ref == "EXT-103")
        int_line = next(ln for ln in lines if ln.external_ref == "EXT-104")

        # 4. Record bank fee & interest adjustments -> Accounting -> back to Banking!
        await bnk.post_adjustment_from_line(
            tenant_id=tenant_id,
            data=BankAdjustmentCreate(statement_line_id=fee_line.id, offset_account_code="5000"),
            notify=False,
        )
        await bnk.post_adjustment_from_line(
            tenant_id=tenant_id,
            data=BankAdjustmentCreate(statement_line_id=int_line.id, offset_account_code="4100"),
            notify=False,
        )
        await worker.process_once()
        await replay_outbox_events(
            pg_manager=pg,
            event_bus=bus,
            tenant_id=tenant_id,
            event_type_prefix="accounting.journal.posted",
        )

        # Auto-match reconciles the newly posted adjustment journals too!
        match2 = await bnk.auto_match(tenant_id=tenant_id, bank_account_id=bank.id)
        assert match2.matched_count == 2

        # 5. Close reconciliation session — zero difference!
        closed = await bnk.close_reconciliation_session(
            tenant_id=tenant_id,
            bank_account_id=bank.id,
            data=ReconciliationSessionCreate(
                statement_date=date.today(),
                statement_ending_balance=Decimal("1290.00"),
                notes="Month-end clean close",
            ),
        )
        assert closed.book_balance == Decimal("1290.00")
        assert closed.reconciled_balance == Decimal("1290.00")
        assert closed.difference == Decimal("0.00")
        assert closed.status == "closed"

        # 6. Verify Accounting Trial Balance matches cleanly
        tb = {r.code: r for r in await acc.get_trial_balance(tenant_id)}
        assert tb["1000"].net_balance == Decimal("290.00")
        assert tb["5000"].net_balance == Decimal("225.00")
        assert tb["4000"].net_balance == Decimal("-500.00")
        assert tb["4100"].net_balance == Decimal("-15.00")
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
            await CustomerInvoiceDetailsDocument.find({"tenant_id": tenant_id}).delete()
            await CustomerInvoiceCustomerProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await BankAccountMetadataDocument.find({"tenant_id": tenant_id}).delete()
            await BankStatementImportDocument.find({"tenant_id": tenant_id}).delete()
            await AccountBalanceProjectionDocument.find({"tenant_id": tenant_id}).delete()
            await ProcessedJournalEventDocument.find({"tenant_id": tenant_id}).delete()
            await AuditLogDocument.find({"tenant_id": tenant_id}).delete()
            async with pg.session() as session, session.begin():
                await session.execute(delete(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id))
                await session.execute(
                    delete(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await mongo.close()
        await pg.close()
