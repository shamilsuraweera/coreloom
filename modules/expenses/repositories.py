"""Repositories scoped strictly to expenses PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.expenses.models_mongo import (
    ExpenseReceiptDocument,
    ExpenseVendorProjectionDocument,
)
from modules.expenses.models_pg import Expense, ExpenseCategory


class ExpenseCategoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, category: ExpenseCategory) -> ExpenseCategory:
        self._session.add(category)
        await self._session.flush()
        return category

    async def get_by_id(
        self, tenant_id: uuid.UUID, category_id: uuid.UUID
    ) -> ExpenseCategory | None:
        stmt = select(ExpenseCategory).where(
            ExpenseCategory.tenant_id == tenant_id,
            ExpenseCategory.id == category_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_codes(
        self, tenant_id: uuid.UUID, codes: list[str]
    ) -> dict[str, ExpenseCategory]:
        if not codes:
            return {}
        stmt = select(ExpenseCategory).where(
            ExpenseCategory.tenant_id == tenant_id,
            ExpenseCategory.code.in_(codes),
        )
        return {c.code: c for c in (await self._session.execute(stmt)).scalars().all()}

    async def list_for_tenant(self, tenant_id: uuid.UUID) -> list[ExpenseCategory]:
        stmt = (
            select(ExpenseCategory)
            .where(ExpenseCategory.tenant_id == tenant_id)
            .order_by(ExpenseCategory.code.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class ExpenseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, expense: Expense) -> Expense:
        self._session.add(expense)
        await self._session.flush()
        return expense

    async def get_by_id(
        self,
        tenant_id: uuid.UUID,
        expense_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> Expense | None:
        stmt = select(Expense).where(
            Expense.tenant_id == tenant_id,
            Expense.id == expense_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(
        self,
        tenant_id: uuid.UUID,
        *,
        status: str | None = None,
        limit: int = 200,
    ) -> list[Expense]:
        stmt = select(Expense).where(Expense.tenant_id == tenant_id)
        if status:
            stmt = stmt.where(Expense.status == status)
        stmt = stmt.order_by(Expense.expense_date.desc(), Expense.created_at.desc()).limit(limit)
        return list((await self._session.execute(stmt)).scalars().all())

    async def totals_by_status(self, tenant_id: uuid.UUID) -> dict[str, Decimal]:
        stmt = (
            select(Expense.status, func.coalesce(func.sum(Expense.total_amount), 0))
            .where(Expense.tenant_id == tenant_id)
            .group_by(Expense.status)
        )
        return {
            status: Decimal(str(total))
            for status, total in (await self._session.execute(stmt)).all()
        }

    async def totals_by_category(
        self, tenant_id: uuid.UUID
    ) -> list[tuple[str, str, str, int, Decimal]]:
        stmt = (
            select(
                ExpenseCategory.code,
                ExpenseCategory.name,
                ExpenseCategory.gl_account_code,
                func.count(Expense.id),
                func.coalesce(func.sum(Expense.total_amount), 0),
            )
            .join(ExpenseCategory, ExpenseCategory.id == Expense.category_id)
            .where(Expense.tenant_id == tenant_id, Expense.status != "rejected")
            .group_by(
                ExpenseCategory.code,
                ExpenseCategory.name,
                ExpenseCategory.gl_account_code,
            )
            .order_by(ExpenseCategory.code.asc())
        )
        rows = (await self._session.execute(stmt)).all()
        return [
            (code, name, gl_code, int(count), Decimal(str(total)))
            for code, name, gl_code, count, total in rows
        ]


class ExpenseMongoRepository:
    """MongoDB persistence for receipt details and event-synced vendor projections."""

    async def upsert_receipt(
        self,
        *,
        tenant_id: uuid.UUID,
        expense_id: uuid.UUID,
        receipt_reference: str = "",
        receipt_filename: str = "",
        notes: str = "",
        tags: list[str] | None = None,
        line_breakdown: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ExpenseReceiptDocument:
        doc = await ExpenseReceiptDocument.find_one({"expense_id": expense_id})
        if doc is None:
            doc = ExpenseReceiptDocument(
                expense_id=expense_id,
                tenant_id=tenant_id,
                receipt_reference=receipt_reference,
                receipt_filename=receipt_filename,
                notes=notes,
                tags=list(tags or []),
                line_breakdown=list(line_breakdown or []),
                metadata=dict(metadata or {}),
            )
            await doc.insert()
        else:
            doc.receipt_reference = receipt_reference
            doc.receipt_filename = receipt_filename
            doc.notes = notes
            doc.tags = list(tags or [])
            doc.line_breakdown = list(line_breakdown or [])
            doc.metadata = dict(metadata or {})
            doc.updated_at = datetime.now(UTC)
            await doc.save()
        return doc

    async def append_payment_metadata(
        self, *, expense_id: uuid.UUID, payment_reference: str
    ) -> None:
        if not payment_reference:
            return
        doc = await ExpenseReceiptDocument.find_one({"expense_id": expense_id})
        if doc is not None:
            doc.metadata["payment_reference"] = payment_reference
            doc.updated_at = datetime.now(UTC)
            await doc.save()

    async def get_receipts_by_expense_ids(
        self, expense_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, ExpenseReceiptDocument]:
        if not expense_ids:
            return {}
        docs = await ExpenseReceiptDocument.find({"expense_id": {"$in": expense_ids}}).to_list()
        return {doc.expense_id: doc for doc in docs}

    async def upsert_vendor_projection(
        self,
        *,
        partner_id: uuid.UUID,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        partner_type: str,
        source_event_id: uuid.UUID,
    ) -> ExpenseVendorProjectionDocument:
        now = datetime.now(UTC)
        doc = await ExpenseVendorProjectionDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = ExpenseVendorProjectionDocument(
                partner_id=partner_id,
                tenant_id=tenant_id,
                code=code,
                name=name,
                partner_type=partner_type,
                source_event_id=source_event_id,
                synced_at=now,
            )
            await doc.insert()
        else:
            doc.code = code
            doc.name = name
            doc.partner_type = partner_type
            doc.source_event_id = source_event_id
            doc.synced_at = now
            doc.updated_at = now
            await doc.save()
        return doc

    async def list_vendors(self, tenant_id: uuid.UUID) -> list[ExpenseVendorProjectionDocument]:
        return (
            await ExpenseVendorProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )
