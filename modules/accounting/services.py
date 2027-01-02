"""Domain services for double-entry accounting and event-driven Mongo projections."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.accounting.models_pg import Account, JournalEntry, JournalLine
from modules.accounting.repositories import (
    AccountingProjectionRepository,
    AccountRepository,
    JournalRepository,
)
from modules.accounting.schemas import (
    AccountCreate,
    AccountRead,
    AccountType,
    ItemProjectionRead,
    JournalEntryCreate,
    JournalEntryRead,
    JournalLineInput,
    JournalLineRead,
    JournalStatus,
    PartnerProjectionRead,
    TrialBalanceRow,
)

JOURNAL_POSTED = "accounting.journal.posted"

DEFAULT_CHART_OF_ACCOUNTS: tuple[tuple[str, str, AccountType], ...] = (
    ("1000", "Cash & Bank", "asset"),
    ("1200", "Accounts Receivable", "asset"),
    ("2000", "Accounts Payable", "liability"),
    ("3000", "Owner Equity", "equity"),
    ("4000", "Product Revenue", "revenue"),
    ("4100", "Service Revenue", "revenue"),
    ("5000", "Operating Expenses", "expense"),
)


def default_account_for_item_type(item_type: str) -> str:
    return "4100" if item_type == "service" else "4000"


def default_control_account_for_partner(partner_type: str) -> str:
    if partner_type == "vendor":
        return "2000"
    return "1200"


class AccountingService:
    """Transactional double-entry ledger + event-driven MongoDB read projections."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._projections = AccountingProjectionRepository()
        self._audit = AuditService()

    async def create_account(
        self,
        *,
        tenant_id: uuid.UUID,
        data: AccountCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> AccountRead:
        async with self._pg.session() as session, session.begin():
            account = Account(
                tenant_id=tenant_id,
                code=data.code,
                name=data.name,
                account_type=data.account_type,
                currency=data.currency,
            )
            await AccountRepository(session).add(account)

        if record_audit:
            await self._audit.record(
                module="accounting",
                action="account.created",
                resource_type="account",
                resource_id=account.id,
                summary=f"Created GL account {account.code} — {account.name}",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "code": account.code,
                    "name": account.name,
                    "account_type": account.account_type,
                },
            )

        return AccountRead(
            id=account.id,
            tenant_id=account.tenant_id,
            code=account.code,
            name=account.name,
            account_type=cast(AccountType, account.account_type),
            currency=account.currency,
            is_active=account.is_active,
            created_at=account.created_at,
        )

    async def ensure_default_chart_of_accounts(self, tenant_id: uuid.UUID) -> int:
        """Idempotently seed standard GL accounts for a tenant; return count created."""
        created = 0
        async with self._pg.session() as session, session.begin():
            repo = AccountRepository(session)
            codes = [c for c, _n, _t in DEFAULT_CHART_OF_ACCOUNTS]
            existing = await repo.get_by_codes(tenant_id, codes)
            for code, name, acc_type in DEFAULT_CHART_OF_ACCOUNTS:
                if code not in existing:
                    await repo.add(
                        Account(
                            tenant_id=tenant_id,
                            code=code,
                            name=name,
                            account_type=acc_type,
                            currency="USD",
                        )
                    )
                    created += 1
        return created

    async def list_accounts(self, tenant_id: uuid.UUID) -> list[AccountRead]:
        async with self._pg.session() as session:
            accounts = await AccountRepository(session).list_for_tenant(tenant_id)
        return [
            AccountRead(
                id=a.id,
                tenant_id=a.tenant_id,
                code=a.code,
                name=a.name,
                account_type=cast(AccountType, a.account_type),
                currency=a.currency,
                is_active=a.is_active,
                created_at=a.created_at,
            )
            for a in accounts
        ]

    async def post_journal_entry(
        self,
        *,
        tenant_id: uuid.UUID,
        data: JournalEntryCreate,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead:
        """Atomically post a balanced journal entry and enqueue `accounting.journal.posted`."""
        async with self._pg.session() as session, session.begin():
            acc_repo = AccountRepository(session)
            requested_codes = sorted({line.account_code for line in data.lines})
            accounts_by_code = await acc_repo.get_by_codes(tenant_id, requested_codes)
            missing = [code for code in requested_codes if code not in accounts_by_code]
            if missing:
                raise ValueError(f"Unknown GL account code(s): {', '.join(missing)}")

            now = datetime.now(UTC)
            entry = JournalEntry(
                tenant_id=tenant_id,
                entry_number=data.entry_number,
                description=data.description,
                entry_date=data.entry_date,
                reference=data.reference,
                status="posted",
                posted_at=now,
                created_by=actor.user_id if actor else None,
            )
            for line_in in data.lines:
                acc = accounts_by_code[line_in.account_code]
                entry.lines.append(
                    JournalLine(
                        account_id=acc.id,
                        debit=line_in.debit,
                        credit=line_in.credit,
                        memo=line_in.memo,
                    )
                )
            await JournalRepository(session).add(entry)
            total_debit = sum((line.debit for line in data.lines), Decimal("0.00"))
            total_credit = sum((line.credit for line in data.lines), Decimal("0.00"))

            event = DomainEvent(
                event_type=JOURNAL_POSTED,
                aggregate_type="journal_entry",
                aggregate_id=entry.id,
                tenant_id=tenant_id,
                payload={
                    "entry_id": str(entry.id),
                    "tenant_id": str(tenant_id),
                    "entry_number": entry.entry_number,
                    "entry_date": entry.entry_date.isoformat(),
                    "description": entry.description,
                    "reference": entry.reference,
                    "total_debit": str(total_debit),
                    "total_credit": str(total_credit),
                    "line_count": len(entry.lines),
                    "lines": [
                        {
                            "account_code": accounts_by_code[line_in.account_code].code,
                            "account_name": accounts_by_code[line_in.account_code].name,
                            "account_type": accounts_by_code[line_in.account_code].account_type,
                            "debit": str(line.debit),
                            "credit": str(line.credit),
                        }
                        for line, line_in in zip(entry.lines, data.lines, strict=True)
                    ],
                },
            )
            await enqueue_event(session, event, notify=notify)

            line_reads = [
                JournalLineRead(
                    id=line.id,
                    account_id=line.account_id,
                    account_code=accounts_by_code[line_in.account_code].code,
                    account_name=accounts_by_code[line_in.account_code].name,
                    debit=line.debit,
                    credit=line.credit,
                    memo=line.memo,
                )
                for line, line_in in zip(entry.lines, data.lines, strict=True)
            ]

        if record_audit:
            await self._audit.record(
                module="accounting",
                action="journal.posted",
                resource_type="journal_entry",
                resource_id=entry.id,
                summary=f"Posted journal {entry.entry_number} ({total_debit:.2f})",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "entry_number": entry.entry_number,
                    "description": entry.description,
                    "total_debit": str(total_debit),
                    "total_credit": str(total_credit),
                },
            )

        return JournalEntryRead(
            id=entry.id,
            tenant_id=entry.tenant_id,
            entry_number=entry.entry_number,
            description=entry.description,
            entry_date=entry.entry_date,
            reference=entry.reference,
            status=cast(JournalStatus, entry.status),
            total_debit=total_debit,
            total_credit=total_credit,
            posted_at=entry.posted_at,
            lines=line_reads,
        )

    async def list_journal_entries(
        self, tenant_id: uuid.UUID, *, limit: int = 100
    ) -> list[JournalEntryRead]:
        async with self._pg.session() as session:
            entries = await JournalRepository(session).list_for_tenant(tenant_id, limit=limit)
        results: list[JournalEntryRead] = []
        for entry in entries:
            total_dr = sum((line.debit for line in entry.lines), Decimal("0.00"))
            total_cr = sum((line.credit for line in entry.lines), Decimal("0.00"))
            results.append(
                JournalEntryRead(
                    id=entry.id,
                    tenant_id=entry.tenant_id,
                    entry_number=entry.entry_number,
                    description=entry.description,
                    entry_date=entry.entry_date,
                    reference=entry.reference,
                    status=cast(JournalStatus, entry.status),
                    total_debit=total_dr,
                    total_credit=total_cr,
                    posted_at=entry.posted_at,
                    lines=[
                        JournalLineRead(
                            id=line.id,
                            account_id=line.account_id,
                            account_code=line.account.code,
                            account_name=line.account.name,
                            debit=line.debit,
                            credit=line.credit,
                            memo=line.memo,
                        )
                        for line in entry.lines
                    ],
                )
            )
        return results

    async def get_trial_balance(self, tenant_id: uuid.UUID) -> list[TrialBalanceRow]:
        async with self._pg.session() as session:
            raw_rows = await JournalRepository(session).trial_balance_rows(tenant_id)
        return [
            TrialBalanceRow(
                account_id=acc.id,
                code=acc.code,
                name=acc.name,
                account_type=cast(AccountType, acc.account_type),
                total_debit=total_dr,
                total_credit=total_cr,
                net_balance=total_dr - total_cr,
            )
            for acc, total_dr, total_cr in raw_rows
        ]

    async def sync_item_projection(self, event: DomainEvent) -> None:
        """Idempotently project a `master_data.item.created` event into MongoDB."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        item_type = str(p.get("item_type", "product"))
        await self._projections.upsert_item_projection(
            item_id=uuid.UUID(str(p["item_id"])),
            tenant_id=tenant_id,
            sku=str(p["sku"]),
            name=str(p["name"]),
            item_type=item_type,
            base_price=str(p.get("base_price", "0.00")),
            currency=str(p.get("currency", "USD")),
            default_account_code=default_account_for_item_type(item_type),
            source_event_id=event.event_id,
        )

    async def sync_partner_projection(self, event: DomainEvent) -> None:
        """Idempotently project a `master_data.partner.created` event into MongoDB."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        partner_type = str(p.get("partner_type", "customer"))
        await self._projections.upsert_partner_projection(
            partner_id=uuid.UUID(str(p["partner_id"])),
            tenant_id=tenant_id,
            code=str(p["code"]),
            name=str(p["name"]),
            partner_type=partner_type,
            default_control_account=default_control_account_for_partner(partner_type),
            source_event_id=event.event_id,
        )

    async def post_sales_invoice_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post AR / Revenue double-entry journal for `sales.order.invoiced`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        order_number = str(p["order_number"]).strip().upper()
        entry_number = f"INV-{order_number}"

        async with self._pg.session() as session:
            existing = await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
            if existing is not None:
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        product_total = Decimal(str(p.get("product_total", "0.00"))).quantize(Decimal("0.01"))
        service_total = Decimal(str(p.get("service_total", "0.00"))).quantize(Decimal("0.01"))

        await self.ensure_default_chart_of_accounts(tenant_id)

        lines: list[JournalLineInput] = [
            JournalLineInput(
                account_code="1200",
                debit=total_amount,
                memo=f"AR for {p.get('customer_code', 'CUST')} / {order_number}",
            )
        ]
        if product_total > 0:
            lines.append(
                JournalLineInput(
                    account_code="4000",
                    credit=product_total,
                    memo=f"Product revenue {order_number}",
                )
            )
        if service_total > 0:
            lines.append(
                JournalLineInput(
                    account_code="4100",
                    credit=service_total,
                    memo=f"Service revenue {order_number}",
                )
            )
        # Fallback if payload didn't split product/service totals
        credited = product_total + service_total
        if credited == 0:
            lines.append(
                JournalLineInput(
                    account_code="4000",
                    credit=total_amount,
                    memo=f"Sales revenue {order_number}",
                )
            )

        entry_date = (
            date.fromisoformat(str(p["order_date"])) if p.get("order_date") else date.today()
        )
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=f"Sales Invoice {order_number} — {p.get('customer_name', '')}".strip(),
                entry_date=entry_date,
                reference=order_number,
                lines=lines,
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_expense_approved_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR Expense / CR AP journal for `expenses.expense.approved`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        expense_number = str(p["expense_number"]).strip().upper()
        entry_number = f"EXP-{expense_number}"

        async with self._pg.session() as session:
            existing = await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
            if existing is not None:
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        requested_gl = str(p.get("gl_account_code") or "5000").strip().upper()
        async with self._pg.session() as session:
            found = await AccountRepository(session).get_by_codes(tenant_id, [requested_gl])
        expense_gl = requested_gl if requested_gl in found else "5000"

        entry_date = (
            date.fromisoformat(str(p["expense_date"])) if p.get("expense_date") else date.today()
        )
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=(
                    f"Approved Expense {expense_number} — {p.get('description', '')}".strip()
                ),
                entry_date=entry_date,
                reference=expense_number,
                lines=[
                    JournalLineInput(
                        account_code=expense_gl,
                        debit=total_amount,
                        memo=f"{p.get('category_code', 'EXP')} {expense_number}",
                    ),
                    JournalLineInput(
                        account_code="2000",
                        credit=total_amount,
                        memo=f"AP for {p.get('vendor_code') or 'MISC'} / {expense_number}",
                    ),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_expense_paid_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR AP / CR Cash & Bank journal for `expenses.expense.paid`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        expense_number = str(p["expense_number"]).strip().upper()
        entry_number = f"EPAY-{expense_number}"

        async with self._pg.session() as session:
            existing = await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
            if existing is not None:
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        paid_date = date.fromisoformat(str(p["paid_date"])) if p.get("paid_date") else date.today()
        method = str(p.get("payment_method", "bank_transfer"))
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=f"Expense Payment {expense_number} ({method})",
                entry_date=paid_date,
                reference=expense_number,
                lines=[
                    JournalLineInput(
                        account_code="2000",
                        debit=total_amount,
                        memo=f"Settle AP for {expense_number}",
                    ),
                    JournalLineInput(
                        account_code="1000",
                        credit=total_amount,
                        memo=f"Paid via {method}",
                    ),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_purchase_bill_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR Expense / CR Accounts Payable for `purchasing.order.billed`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        po_number = str(p["po_number"]).strip().upper()
        entry_number = f"PBILL-{po_number}"

        async with self._pg.session() as session:
            existing = await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
            if existing is not None:
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        order_date = (
            date.fromisoformat(str(p["order_date"])) if p.get("order_date") else date.today()
        )
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=f"Vendor Bill {po_number} — {p.get('vendor_name', '')}".strip(),
                entry_date=order_date,
                reference=po_number,
                lines=[
                    JournalLineInput(
                        account_code="5000",
                        debit=total_amount,
                        memo=f"Purchase bill {po_number}",
                    ),
                    JournalLineInput(
                        account_code="2000",
                        credit=total_amount,
                        memo=f"AP for {p.get('vendor_code', 'VEND')} / {po_number}",
                    ),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_credit_bill_issued_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post AP/AR reversal journal for `credit_bills.bill.issued`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        credit_number = str(p["credit_number"]).strip().upper()
        entry_number = f"CBN-{credit_number}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        bill_type = str(p.get("bill_type", "vendor_credit"))
        if bill_type == "customer_credit":
            dr_code, cr_code = "4000", "1200"
            desc = f"Customer Credit Note {credit_number}"
        else:
            dr_code, cr_code = "2000", "5000"
            desc = f"Vendor Credit Bill {credit_number}"

        bill_date = date.fromisoformat(str(p["bill_date"])) if p.get("bill_date") else date.today()
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=f"{desc} — {p.get('reason', '')}".strip(),
                entry_date=bill_date,
                reference=p.get("reference_doc") or credit_number,
                lines=[
                    JournalLineInput(account_code=dr_code, debit=total_amount, memo=credit_number),
                    JournalLineInput(account_code=cr_code, credit=total_amount, memo=credit_number),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_credit_bill_refunded_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post cash refund settlement for `credit_bills.bill.refunded`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        credit_number = str(p["credit_number"]).strip().upper()
        entry_number = f"CBR-{credit_number}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        bill_type = str(p.get("bill_type", "vendor_credit"))
        if bill_type == "customer_credit":
            dr_code, cr_code = "1200", "1000"
            desc = f"Customer Refund {credit_number}"
        else:
            dr_code, cr_code = "1000", "2000"
            desc = f"Vendor Refund {credit_number}"

        refund_date = (
            date.fromisoformat(str(p["refund_date"])) if p.get("refund_date") else date.today()
        )
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=desc,
                entry_date=refund_date,
                reference=credit_number,
                lines=[
                    JournalLineInput(account_code=dr_code, debit=total_amount, memo=credit_number),
                    JournalLineInput(account_code=cr_code, credit=total_amount, memo=credit_number),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_sales_payment_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR Cash / CR AR journal for `sales.order.paid`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        order_number = str(p["order_number"]).strip().upper()
        entry_number = f"SPAY-{order_number}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        paid_date = date.fromisoformat(str(p["paid_date"])) if p.get("paid_date") else date.today()
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=(
                    f"Customer Payment {order_number} — {p.get('customer_name', '')}".strip()
                ),
                entry_date=paid_date,
                reference=order_number,
                lines=[
                    JournalLineInput(account_code="1000", debit=total_amount, memo=order_number),
                    JournalLineInput(account_code="1200", credit=total_amount, memo=order_number),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_purchase_payment_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR AP / CR Cash journal for `purchasing.order.paid`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        po_number = str(p["po_number"]).strip().upper()
        entry_number = f"PPAY-{po_number}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        paid_date = date.fromisoformat(str(p["paid_date"])) if p.get("paid_date") else date.today()
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=f"Vendor Payment {po_number} — {p.get('vendor_name', '')}".strip(),
                entry_date=paid_date,
                reference=po_number,
                lines=[
                    JournalLineInput(account_code="2000", debit=total_amount, memo=po_number),
                    JournalLineInput(account_code="1000", credit=total_amount, memo=po_number),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_vendor_bill_posted_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR Expense / CR AP for standalone `vendor_bills.bill.posted`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        bill_number = str(p["bill_number"]).strip().upper()
        entry_number = f"VBILL-{bill_number}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        bill_date = date.fromisoformat(str(p["bill_date"])) if p.get("bill_date") else date.today()
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=f"Vendor Bill {bill_number} — {p.get('vendor_name', '')}".strip(),
                entry_date=bill_date,
                reference=bill_number,
                lines=[
                    JournalLineInput(account_code="5000", debit=total_amount, memo=bill_number),
                    JournalLineInput(account_code="2000", credit=total_amount, memo=bill_number),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_vendor_bill_paid_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR AP / CR Cash for `vendor_bills.bill.paid` (partial or full)."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        payment_number = str(p["payment_number"]).strip().upper()
        entry_number = f"VPAY-{payment_number}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        amount = Decimal(str(p["amount"])).quantize(Decimal("0.01"))
        if amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        pay_date = (
            date.fromisoformat(str(p["payment_date"])) if p.get("payment_date") else date.today()
        )
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=(
                    f"Vendor Bill Payment {payment_number} — {p.get('vendor_name', '')}".strip()
                ),
                entry_date=pay_date,
                reference=str(p.get("bill_number", payment_number)),
                lines=[
                    JournalLineInput(account_code="2000", debit=amount, memo=payment_number),
                    JournalLineInput(account_code="1000", credit=amount, memo=payment_number),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_customer_invoice_posted_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR AR / CR Revenue for `customer_invoices.invoice.posted`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        invoice_number = str(p["invoice_number"]).strip().upper()
        entry_number = f"CINV-{invoice_number}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        total_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))
        if total_amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        requested_gl = str(p.get("revenue_account_code") or "4000").strip().upper()
        async with self._pg.session() as session:
            found = await AccountRepository(session).get_by_codes(tenant_id, [requested_gl])
        rev_gl = requested_gl if requested_gl in found else "4000"

        inv_date = (
            date.fromisoformat(str(p["invoice_date"])) if p.get("invoice_date") else date.today()
        )
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=(
                    f"Customer Invoice {invoice_number} — {p.get('customer_name', '')}".strip()
                ),
                entry_date=inv_date,
                reference=invoice_number,
                lines=[
                    JournalLineInput(account_code="1200", debit=total_amount, memo=invoice_number),
                    JournalLineInput(account_code=rev_gl, credit=total_amount, memo=invoice_number),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_customer_invoice_paid_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post DR Cash / CR AR for `customer_invoices.invoice.paid`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        payment_number = str(p["payment_number"]).strip().upper()
        entry_number = f"CPAY-{payment_number}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        amount = Decimal(str(p["amount"])).quantize(Decimal("0.01"))
        if amount <= 0:
            return None

        await self.ensure_default_chart_of_accounts(tenant_id)
        pay_date = (
            date.fromisoformat(str(p["payment_date"])) if p.get("payment_date") else date.today()
        )
        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=(
                    f"Customer Receipt {payment_number} — {p.get('customer_name', '')}".strip()
                ),
                entry_date=pay_date,
                reference=str(p.get("invoice_number", payment_number)),
                lines=[
                    JournalLineInput(account_code="1000", debit=amount, memo=payment_number),
                    JournalLineInput(account_code="1200", credit=amount, memo=payment_number),
                ],
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def post_bank_adjustment_journal(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
        record_audit: bool = True,
    ) -> JournalEntryRead | None:
        """Idempotently post bank fee/interest adjustment for `banking.adjustment.posted`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        ext_ref = str(p["external_ref"]).strip().upper()
        entry_number = f"BNKADJ-{ext_ref[:55]}"

        async with self._pg.session() as session:
            if (
                await JournalRepository(session).get_by_entry_number(tenant_id, entry_number)
                is not None
            ):
                return None

        amount = Decimal(str(p["amount"])).quantize(Decimal("0.01"))
        if amount <= 0:
            return None

        direction = str(p.get("direction", "outflow"))
        await self.ensure_default_chart_of_accounts(tenant_id)
        req_bank_gl = str(p.get("gl_account_code") or "1000").strip().upper()
        req_offset_gl = (
            str(p.get("offset_account_code") or ("5000" if direction == "outflow" else "4100"))
            .strip()
            .upper()
        )
        async with self._pg.session() as session:
            found = await AccountRepository(session).get_by_codes(
                tenant_id, [req_bank_gl, req_offset_gl]
            )
        bank_gl = req_bank_gl if req_bank_gl in found else "1000"
        default_off = "5000" if direction == "outflow" else "4100"
        offset_gl = req_offset_gl if req_offset_gl in found else default_off

        txn_date = date.fromisoformat(str(p["txn_date"])) if p.get("txn_date") else date.today()
        desc = str(p.get("description") or f"Bank Adjustment {ext_ref}").strip()
        if direction == "outflow":
            lines = [
                JournalLineInput(account_code=offset_gl, debit=amount, memo=ext_ref),
                JournalLineInput(account_code=bank_gl, credit=amount, memo=ext_ref),
            ]
        else:
            lines = [
                JournalLineInput(account_code=bank_gl, debit=amount, memo=ext_ref),
                JournalLineInput(account_code=offset_gl, credit=amount, memo=ext_ref),
            ]

        return await self.post_journal_entry(
            tenant_id=tenant_id,
            data=JournalEntryCreate(
                entry_number=entry_number,
                description=f"Bank Adjustment ({direction}) — {desc}"[:250],
                entry_date=txn_date,
                reference=ext_ref,
                lines=lines,
            ),
            notify=notify,
            record_audit=record_audit,
        )

    async def list_item_projections(self, tenant_id: uuid.UUID) -> list[ItemProjectionRead]:
        docs = await self._projections.list_item_projections(tenant_id)
        return [
            ItemProjectionRead(
                item_id=d.item_id,
                sku=d.sku,
                name=d.name,
                item_type=d.item_type,
                base_price=d.base_price,
                currency=d.currency,
                default_account_code=d.default_account_code,
                synced_at=d.synced_at,
            )
            for d in docs
        ]

    async def list_partner_projections(self, tenant_id: uuid.UUID) -> list[PartnerProjectionRead]:
        docs = await self._projections.list_partner_projections(tenant_id)
        return [
            PartnerProjectionRead(
                partner_id=d.partner_id,
                code=d.code,
                name=d.name,
                partner_type=d.partner_type,
                default_control_account=d.default_control_account,
                synced_at=d.synced_at,
            )
            for d in docs
        ]
