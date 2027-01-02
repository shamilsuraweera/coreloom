"""Repositories scoped strictly to customer_invoices PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.customer_invoices.models_mongo import (
    CustomerInvoiceCustomerProjectionDocument,
    CustomerInvoiceDetailsDocument,
)
from modules.customer_invoices.models_pg import CustomerInvoice, CustomerInvoicePayment


class CustomerInvoiceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, invoice: CustomerInvoice) -> CustomerInvoice:
        self._session.add(invoice)
        await self._session.flush()
        return invoice

    async def get_by_id(
        self,
        tenant_id: uuid.UUID,
        invoice_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> CustomerInvoice | None:
        stmt = select(CustomerInvoice).where(
            CustomerInvoice.tenant_id == tenant_id,
            CustomerInvoice.id == invoice_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_number(
        self,
        tenant_id: uuid.UUID,
        invoice_number: str,
        *,
        for_update: bool = False,
    ) -> CustomerInvoice | None:
        stmt = select(CustomerInvoice).where(
            CustomerInvoice.tenant_id == tenant_id,
            CustomerInvoice.invoice_number == invoice_number,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_reference(
        self,
        tenant_id: uuid.UUID,
        reference_doc: str,
        *,
        for_update: bool = False,
    ) -> CustomerInvoice | None:
        stmt = select(CustomerInvoice).where(
            CustomerInvoice.tenant_id == tenant_id,
            CustomerInvoice.reference_doc == reference_doc,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[CustomerInvoice]:
        stmt = (
            select(CustomerInvoice)
            .where(CustomerInvoice.tenant_id == tenant_id)
            .order_by(CustomerInvoice.due_date.asc(), CustomerInvoice.created_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class CustomerInvoicePaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, payment: CustomerInvoicePayment) -> CustomerInvoicePayment:
        self._session.add(payment)
        await self._session.flush()
        return payment

    async def count_for_invoice(self, invoice_id: uuid.UUID) -> int:
        stmt = select(func.count(CustomerInvoicePayment.id)).where(
            CustomerInvoicePayment.invoice_id == invoice_id
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def list_for_tenant(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[CustomerInvoicePayment]:
        stmt = (
            select(CustomerInvoicePayment)
            .where(CustomerInvoicePayment.tenant_id == tenant_id)
            .order_by(CustomerInvoicePayment.occurred_at.desc(), CustomerInvoicePayment.id.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class CustomerInvoiceMongoRepository:
    """MongoDB persistence for invoice details, credit dedup, and customers."""

    async def upsert_details(
        self,
        *,
        tenant_id: uuid.UUID,
        invoice_id: uuid.UUID,
        notes: str = "",
        attachment_ref: str = "",
        tags: list[str] | None = None,
        line_items: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CustomerInvoiceDetailsDocument:
        doc = await CustomerInvoiceDetailsDocument.find_one({"invoice_id": invoice_id})
        if doc is None:
            doc = CustomerInvoiceDetailsDocument(
                invoice_id=invoice_id,
                tenant_id=tenant_id,
                notes=notes,
                attachment_ref=attachment_ref,
                tags=list(tags or []),
                line_items=list(line_items or []),
                metadata=dict(metadata or {}),
            )
            await doc.insert()
        else:
            doc.notes = notes
            doc.attachment_ref = attachment_ref
            doc.tags = list(tags or [])
            doc.line_items = list(line_items or [])
            doc.metadata = dict(metadata or {})
            doc.updated_at = datetime.now(UTC)
            await doc.save()
        return doc

    async def mark_credit_applied(
        self, *, tenant_id: uuid.UUID, invoice_id: uuid.UUID, event_id: str
    ) -> bool:
        doc = await CustomerInvoiceDetailsDocument.find_one({"invoice_id": invoice_id})
        if doc is None:
            doc = CustomerInvoiceDetailsDocument(
                invoice_id=invoice_id,
                tenant_id=tenant_id,
                applied_credit_events=[event_id],
            )
            await doc.insert()
            return True
        if event_id in doc.applied_credit_events:
            return False
        doc.applied_credit_events.append(event_id)
        doc.updated_at = datetime.now(UTC)
        await doc.save()
        return True

    async def get_details_by_ids(
        self, invoice_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, CustomerInvoiceDetailsDocument]:
        if not invoice_ids:
            return {}
        docs = await CustomerInvoiceDetailsDocument.find(
            {"invoice_id": {"$in": invoice_ids}}
        ).to_list()
        return {d.invoice_id: d for d in docs}

    async def upsert_customer_projection(
        self,
        *,
        partner_id: uuid.UUID,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        partner_type: str,
        source_event_id: uuid.UUID,
    ) -> CustomerInvoiceCustomerProjectionDocument:
        now = datetime.now(UTC)
        doc = await CustomerInvoiceCustomerProjectionDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = CustomerInvoiceCustomerProjectionDocument(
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

    async def list_customers(
        self, tenant_id: uuid.UUID
    ) -> list[CustomerInvoiceCustomerProjectionDocument]:
        return (
            await CustomerInvoiceCustomerProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )
