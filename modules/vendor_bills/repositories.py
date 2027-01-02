"""Repositories scoped strictly to vendor_bills PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.vendor_bills.models_mongo import (
    VendorBillDetailsDocument,
    VendorBillVendorProjectionDocument,
)
from modules.vendor_bills.models_pg import VendorBill, VendorBillPayment


class VendorBillRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, bill: VendorBill) -> VendorBill:
        self._session.add(bill)
        await self._session.flush()
        return bill

    async def get_by_id(
        self,
        tenant_id: uuid.UUID,
        bill_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> VendorBill | None:
        stmt = select(VendorBill).where(
            VendorBill.tenant_id == tenant_id,
            VendorBill.id == bill_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_number(
        self,
        tenant_id: uuid.UUID,
        bill_number: str,
        *,
        for_update: bool = False,
    ) -> VendorBill | None:
        stmt = select(VendorBill).where(
            VendorBill.tenant_id == tenant_id,
            VendorBill.bill_number == bill_number,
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
    ) -> VendorBill | None:
        stmt = select(VendorBill).where(
            VendorBill.tenant_id == tenant_id,
            VendorBill.reference_doc == reference_doc,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[VendorBill]:
        stmt = (
            select(VendorBill)
            .where(VendorBill.tenant_id == tenant_id)
            .order_by(VendorBill.due_date.asc(), VendorBill.created_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class VendorBillPaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, payment: VendorBillPayment) -> VendorBillPayment:
        self._session.add(payment)
        await self._session.flush()
        return payment

    async def count_for_bill(self, bill_id: uuid.UUID) -> int:
        stmt = select(func.count(VendorBillPayment.id)).where(VendorBillPayment.bill_id == bill_id)
        return int((await self._session.execute(stmt)).scalar_one())

    async def list_for_tenant(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[VendorBillPayment]:
        stmt = (
            select(VendorBillPayment)
            .where(VendorBillPayment.tenant_id == tenant_id)
            .order_by(VendorBillPayment.occurred_at.desc(), VendorBillPayment.id.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class VendorBillMongoRepository:
    """MongoDB persistence for bill details, idempotent credit tracking, and vendors."""

    async def upsert_details(
        self,
        *,
        tenant_id: uuid.UUID,
        bill_id: uuid.UUID,
        notes: str = "",
        attachment_ref: str = "",
        tags: list[str] | None = None,
        line_items: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> VendorBillDetailsDocument:
        doc = await VendorBillDetailsDocument.find_one({"bill_id": bill_id})
        if doc is None:
            doc = VendorBillDetailsDocument(
                bill_id=bill_id,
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
        self, *, tenant_id: uuid.UUID, bill_id: uuid.UUID, event_id: str
    ) -> bool:
        """Return True if newly recorded, False if this credit event was already applied."""
        doc = await VendorBillDetailsDocument.find_one({"bill_id": bill_id})
        if doc is None:
            doc = VendorBillDetailsDocument(
                bill_id=bill_id,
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
        self, bill_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, VendorBillDetailsDocument]:
        if not bill_ids:
            return {}
        docs = await VendorBillDetailsDocument.find({"bill_id": {"$in": bill_ids}}).to_list()
        return {d.bill_id: d for d in docs}

    async def upsert_vendor_projection(
        self,
        *,
        partner_id: uuid.UUID,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        partner_type: str,
        source_event_id: uuid.UUID,
    ) -> VendorBillVendorProjectionDocument:
        now = datetime.now(UTC)
        doc = await VendorBillVendorProjectionDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = VendorBillVendorProjectionDocument(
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

    async def list_vendors(self, tenant_id: uuid.UUID) -> list[VendorBillVendorProjectionDocument]:
        return (
            await VendorBillVendorProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )
