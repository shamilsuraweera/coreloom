"""Domain services for expense categories, approval lifecycle, receipts, and events."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.expenses.models_mongo import ExpenseReceiptDocument
from modules.expenses.models_pg import Expense, ExpenseCategory
from modules.expenses.repositories import (
    ExpenseCategoryRepository,
    ExpenseMongoRepository,
    ExpenseRepository,
)
from modules.expenses.schemas import (
    CategoryCreate,
    CategoryRead,
    ExpenseCategorySummary,
    ExpenseCreate,
    ExpensePayInput,
    ExpenseRead,
    ExpenseRejectInput,
    ExpenseStatus,
    ExpenseSummaryRead,
    ExpenseVendorOption,
    PaymentMethod,
)

EXPENSE_APPROVED = "expenses.expense.approved"
EXPENSE_PAID = "expenses.expense.paid"

DEFAULT_EXPENSE_CATEGORIES: tuple[tuple[str, str, str], ...] = (
    ("TRAVEL", "Travel & Lodging", "5000"),
    ("OFFICE", "Office Supplies", "5000"),
    ("SOFTWARE", "Software & SaaS", "5000"),
    ("UTILITIES", "Utilities & Telecom", "5000"),
    ("MARKETING", "Marketing & Ads", "5000"),
    ("MEALS", "Meals & Entertainment", "5000"),
)


def _to_expense_read(expense: Expense, receipt: ExpenseReceiptDocument | None) -> ExpenseRead:
    return ExpenseRead(
        id=expense.id,
        tenant_id=expense.tenant_id,
        expense_number=expense.expense_number,
        category_id=expense.category_id,
        category_code=expense.category.code,
        category_name=expense.category.name,
        gl_account_code=expense.category.gl_account_code,
        vendor_id=expense.vendor_id,
        vendor_code=expense.vendor_code,
        vendor_name=expense.vendor_name,
        description=expense.description,
        expense_date=expense.expense_date,
        amount=expense.amount,
        tax_amount=expense.tax_amount,
        total_amount=expense.total_amount,
        currency=expense.currency,
        payment_method=cast(PaymentMethod, expense.payment_method),
        status=cast(ExpenseStatus, expense.status),
        rejection_reason=expense.rejection_reason,
        approved_at=expense.approved_at,
        paid_at=expense.paid_at,
        receipt_reference=receipt.receipt_reference if receipt else "",
        receipt_filename=receipt.receipt_filename if receipt else "",
        notes=receipt.notes if receipt else "",
        tags=list(receipt.tags) if receipt else [],
        line_breakdown=list(receipt.line_breakdown) if receipt else [],
        created_at=expense.created_at,
    )


class ExpensesService:
    """Manages expense lifecycle, Mongo receipt metadata, vendor sync, and outbox events."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._mongo = ExpenseMongoRepository()
        self._audit = AuditService()

    async def create_category(self, *, tenant_id: uuid.UUID, data: CategoryCreate) -> CategoryRead:
        async with self._pg.session() as session, session.begin():
            category = ExpenseCategory(
                tenant_id=tenant_id,
                code=data.code,
                name=data.name,
                gl_account_code=data.gl_account_code,
            )
            await ExpenseCategoryRepository(session).add(category)
        return CategoryRead(
            id=category.id,
            tenant_id=category.tenant_id,
            code=category.code,
            name=category.name,
            gl_account_code=category.gl_account_code,
            is_active=category.is_active,
            created_at=category.created_at,
        )

    async def ensure_default_categories(self, tenant_id: uuid.UUID) -> int:
        created = 0
        async with self._pg.session() as session, session.begin():
            repo = ExpenseCategoryRepository(session)
            codes = [c for c, _n, _gl in DEFAULT_EXPENSE_CATEGORIES]
            existing = await repo.get_by_codes(tenant_id, codes)
            for code, name, gl_code in DEFAULT_EXPENSE_CATEGORIES:
                if code not in existing:
                    await repo.add(
                        ExpenseCategory(
                            tenant_id=tenant_id,
                            code=code,
                            name=name,
                            gl_account_code=gl_code,
                        )
                    )
                    created += 1
        return created

    async def list_categories(self, tenant_id: uuid.UUID) -> list[CategoryRead]:
        async with self._pg.session() as session:
            rows = await ExpenseCategoryRepository(session).list_for_tenant(tenant_id)
        return [
            CategoryRead(
                id=c.id,
                tenant_id=c.tenant_id,
                code=c.code,
                name=c.name,
                gl_account_code=c.gl_account_code,
                is_active=c.is_active,
                created_at=c.created_at,
            )
            for c in rows
        ]

    async def create_expense(
        self,
        *,
        tenant_id: uuid.UUID,
        data: ExpenseCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> ExpenseRead:
        total_amount = data.total_amount
        async with self._pg.session() as session, session.begin():
            category = await ExpenseCategoryRepository(session).get_by_id(
                tenant_id, data.category_id
            )
            if category is None:
                raise LookupError(f"Expense category '{data.category_id}' not found.")

            expense = Expense(
                tenant_id=tenant_id,
                expense_number=data.expense_number,
                category_id=category.id,
                vendor_id=data.vendor_id,
                vendor_code=data.vendor_code,
                vendor_name=data.vendor_name,
                description=data.description,
                expense_date=data.expense_date,
                amount=data.amount,
                tax_amount=data.tax_amount,
                total_amount=total_amount,
                currency=data.currency,
                payment_method=data.payment_method,
                status="draft",
                created_by=actor.user_id if actor else None,
            )
            await ExpenseRepository(session).add(expense)
            await session.refresh(expense, attribute_names=["category"])

        receipt = await self._mongo.upsert_receipt(
            tenant_id=tenant_id,
            expense_id=expense.id,
            receipt_reference=data.receipt_reference,
            receipt_filename=data.receipt_filename,
            notes=data.notes,
            tags=data.tags,
            line_breakdown=data.line_breakdown,
            metadata=data.metadata,
        )

        if record_audit:
            await self._audit.record(
                module="expenses",
                action="expense.created",
                resource_type="expense",
                resource_id=expense.id,
                summary=(
                    f"Created expense {expense.expense_number} "
                    f"({expense.currency} {total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "expense_number": expense.expense_number,
                    "category": category.code,
                    "total_amount": str(total_amount),
                    "status": expense.status,
                },
            )

        return _to_expense_read(expense, receipt)

    async def submit_expense(
        self,
        *,
        tenant_id: uuid.UUID,
        expense_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> ExpenseRead:
        async with self._pg.session() as session, session.begin():
            expense = await ExpenseRepository(session).get_by_id(
                tenant_id, expense_id, for_update=True
            )
            if expense is None:
                raise LookupError(f"Expense '{expense_id}' not found.")
            if expense.status not in ("draft", "rejected"):
                raise ValueError(
                    f"Only draft or rejected expenses can be submitted (got '{expense.status}')."
                )
            expense.status = "submitted"
            expense.rejection_reason = None
            await session.flush()

        if record_audit:
            await self._audit.record(
                module="expenses",
                action="expense.submitted",
                resource_type="expense",
                resource_id=expense.id,
                summary=f"Submitted expense {expense.expense_number} for approval",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "submitted"},
            )

        receipts = await self._mongo.get_receipts_by_expense_ids([expense.id])
        return _to_expense_read(expense, receipts.get(expense.id))

    async def approve_expense(
        self,
        *,
        tenant_id: uuid.UUID,
        expense_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> ExpenseRead:
        """Atomically approve expense and emit `expenses.expense.approved` (triggers AP JE)."""
        async with self._pg.session() as session, session.begin():
            expense = await ExpenseRepository(session).get_by_id(
                tenant_id, expense_id, for_update=True
            )
            if expense is None:
                raise LookupError(f"Expense '{expense_id}' not found.")
            if expense.status != "submitted":
                raise ValueError(
                    f"Only submitted expenses can be approved (got '{expense.status}')."
                )
            expense.status = "approved"
            expense.approved_at = datetime.now(UTC)
            expense.approved_by = actor.user_id if actor else None
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=EXPENSE_APPROVED,
                    aggregate_type="expense",
                    aggregate_id=expense.id,
                    tenant_id=tenant_id,
                    payload={
                        "expense_id": str(expense.id),
                        "tenant_id": str(tenant_id),
                        "expense_number": expense.expense_number,
                        "expense_date": expense.expense_date.isoformat(),
                        "category_code": expense.category.code,
                        "gl_account_code": expense.category.gl_account_code,
                        "vendor_id": str(expense.vendor_id) if expense.vendor_id else None,
                        "vendor_code": expense.vendor_code,
                        "vendor_name": expense.vendor_name,
                        "description": expense.description,
                        "amount": str(expense.amount),
                        "tax_amount": str(expense.tax_amount),
                        "total_amount": str(expense.total_amount),
                        "currency": expense.currency,
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="expenses",
                action="expense.approved",
                resource_type="expense",
                resource_id=expense.id,
                summary=(
                    f"Approved expense {expense.expense_number} "
                    f"({expense.currency} {expense.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "approved", "total_amount": str(expense.total_amount)},
            )

        receipts = await self._mongo.get_receipts_by_expense_ids([expense.id])
        return _to_expense_read(expense, receipts.get(expense.id))

    async def reject_expense(
        self,
        *,
        tenant_id: uuid.UUID,
        expense_id: uuid.UUID,
        data: ExpenseRejectInput,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> ExpenseRead:
        async with self._pg.session() as session, session.begin():
            expense = await ExpenseRepository(session).get_by_id(
                tenant_id, expense_id, for_update=True
            )
            if expense is None:
                raise LookupError(f"Expense '{expense_id}' not found.")
            if expense.status != "submitted":
                raise ValueError(
                    f"Only submitted expenses can be rejected (got '{expense.status}')."
                )
            expense.status = "rejected"
            expense.rejection_reason = data.reason
            await session.flush()

        if record_audit:
            await self._audit.record(
                module="expenses",
                action="expense.rejected",
                resource_type="expense",
                resource_id=expense.id,
                summary=f"Rejected expense {expense.expense_number}: {data.reason}",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "rejected", "reason": data.reason},
            )

        receipts = await self._mongo.get_receipts_by_expense_ids([expense.id])
        return _to_expense_read(expense, receipts.get(expense.id))

    async def pay_expense(
        self,
        *,
        tenant_id: uuid.UUID,
        expense_id: uuid.UUID,
        data: ExpensePayInput,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> ExpenseRead:
        """Atomically mark expense paid and emit `expenses.expense.paid` (clears AP vs Cash)."""
        async with self._pg.session() as session, session.begin():
            expense = await ExpenseRepository(session).get_by_id(
                tenant_id, expense_id, for_update=True
            )
            if expense is None:
                raise LookupError(f"Expense '{expense_id}' not found.")
            if expense.status != "approved":
                raise ValueError(f"Only approved expenses can be paid (got '{expense.status}').")
            expense.status = "paid"
            expense.paid_at = datetime.now(UTC)
            expense.paid_by = actor.user_id if actor else None
            if data.payment_method is not None:
                expense.payment_method = data.payment_method
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=EXPENSE_PAID,
                    aggregate_type="expense",
                    aggregate_id=expense.id,
                    tenant_id=tenant_id,
                    payload={
                        "expense_id": str(expense.id),
                        "tenant_id": str(tenant_id),
                        "expense_number": expense.expense_number,
                        "paid_date": data.paid_date.isoformat(),
                        "payment_method": expense.payment_method,
                        "payment_reference": data.payment_reference,
                        "vendor_code": expense.vendor_code,
                        "vendor_name": expense.vendor_name,
                        "total_amount": str(expense.total_amount),
                        "currency": expense.currency,
                    },
                ),
                notify=notify,
            )

        if data.payment_reference:
            await self._mongo.append_payment_metadata(
                expense_id=expense.id, payment_reference=data.payment_reference
            )

        if record_audit:
            await self._audit.record(
                module="expenses",
                action="expense.paid",
                resource_type="expense",
                resource_id=expense.id,
                summary=(
                    f"Paid expense {expense.expense_number} via {expense.payment_method} "
                    f"({expense.currency} {expense.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "status": "paid",
                    "payment_method": expense.payment_method,
                    "total_amount": str(expense.total_amount),
                },
            )

        receipts = await self._mongo.get_receipts_by_expense_ids([expense.id])
        return _to_expense_read(expense, receipts.get(expense.id))

    async def list_expenses(
        self,
        tenant_id: uuid.UUID,
        *,
        status: str | None = None,
        limit: int = 200,
    ) -> list[ExpenseRead]:
        async with self._pg.session() as session:
            expenses = await ExpenseRepository(session).list_for_tenant(
                tenant_id, status=status, limit=limit
            )
        receipts = await self._mongo.get_receipts_by_expense_ids([e.id for e in expenses])
        return [_to_expense_read(e, receipts.get(e.id)) for e in expenses]

    async def get_summary(self, tenant_id: uuid.UUID) -> ExpenseSummaryRead:
        async with self._pg.session() as session:
            repo = ExpenseRepository(session)
            by_status = await repo.totals_by_status(tenant_id)
            by_cat_rows = await repo.totals_by_category(tenant_id)

        total_count = sum(count for _c, _n, _g, count, _t in by_cat_rows)
        return ExpenseSummaryRead(
            total_count=total_count,
            draft_total=by_status.get("draft", Decimal("0.00")),
            submitted_total=by_status.get("submitted", Decimal("0.00")),
            approved_total=by_status.get("approved", Decimal("0.00")),
            paid_total=by_status.get("paid", Decimal("0.00")),
            rejected_total=by_status.get("rejected", Decimal("0.00")),
            by_category=[
                ExpenseCategorySummary(
                    category_code=code,
                    category_name=name,
                    gl_account_code=gl_code,
                    expense_count=count,
                    total_amount=total,
                )
                for code, name, gl_code, count, total in by_cat_rows
            ],
        )

    async def sync_vendor_projection(self, event: DomainEvent) -> None:
        """Project `master_data.partner.created` (vendor/both) into MongoDB."""
        p = event.payload
        partner_type = str(p.get("partner_type", "customer"))
        if partner_type == "customer":
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._mongo.upsert_vendor_projection(
            partner_id=uuid.UUID(str(p["partner_id"])),
            tenant_id=tenant_id,
            code=str(p["code"]),
            name=str(p["name"]),
            partner_type=partner_type,
            source_event_id=event.event_id,
        )

    async def list_vendor_options(self, tenant_id: uuid.UUID) -> list[ExpenseVendorOption]:
        docs = await self._mongo.list_vendors(tenant_id)
        return [
            ExpenseVendorOption(
                partner_id=d.partner_id,
                code=d.code,
                name=d.name,
                partner_type=d.partner_type,
                synced_at=d.synced_at,
            )
            for d in docs
        ]
