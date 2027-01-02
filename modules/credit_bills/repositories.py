"""Repositories scoped strictly to credit_bills PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.credit_bills.models_mongo import (
    CreditBillDetailsDocument,
    CreditBillPartnerProjectionDocument,
    CreditBillSourceProjectionDocument,
)
from modules.credit_bills.models_pg import CreditBill


class CreditBillRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, bill: CreditBill) -> CreditBill:
        self._session.add(bill)
        await self._session.flush()
        return bill

    async def get_by_id(
        self,
        tenant_id: uuid.UUID,
        bill_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> CreditBill | None:
        stmt = select(CreditBill).where(
            CreditBill.tenant_id == tenant_id,
            CreditBill.id == bill_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[CreditBill]:
        stmt = (
            select(CreditBill)
            .where(CreditBill.tenant_id == tenant_id)
            .order_by(CreditBill.bill_date.desc(), CreditBill.created_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class CreditBillMongoRepository:
    """MongoDB persistence for credit bill details and event-synced projections."""

    async def upsert_details(
        self,
        *,
        tenant_id: uuid.UUID,
        credit_bill_id: uuid.UUID,
        notes: str = "",
        attachment_ref: str = "",
        tags: list[str] | None = None,
        line_breakdown: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CreditBillDetailsDocument:
        doc = await CreditBillDetailsDocument.find_one({"credit_bill_id": credit_bill_id})
        if doc is None:
            doc = CreditBillDetailsDocument(
                credit_bill_id=credit_bill_id,
                tenant_id=tenant_id,
                notes=notes,
                attachment_ref=attachment_ref,
                tags=list(tags or []),
                line_breakdown=list(line_breakdown or []),
                metadata=dict(metadata or {}),
            )
            await doc.insert()
        else:
            doc.notes = notes
            doc.attachment_ref = attachment_ref
            doc.tags = list(tags or [])
            doc.line_breakdown = list(line_breakdown or [])
            doc.metadata = dict(metadata or {})
            doc.updated_at = datetime.now(UTC)
            await doc.save()
        return doc

    async def get_details_by_ids(
        self, bill_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, CreditBillDetailsDocument]:
        if not bill_ids:
            return {}
        docs = await CreditBillDetailsDocument.find({"credit_bill_id": {"$in": bill_ids}}).to_list()
        return {doc.credit_bill_id: doc for doc in docs}

    async def upsert_partner_projection(
        self,
        *,
        partner_id: uuid.UUID,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        partner_type: str,
        source_event_id: uuid.UUID,
    ) -> CreditBillPartnerProjectionDocument:
        now = datetime.now(UTC)
        doc = await CreditBillPartnerProjectionDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = CreditBillPartnerProjectionDocument(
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

    async def upsert_source_projection(
        self,
        *,
        source_type: str,
        source_id: uuid.UUID,
        doc_number: str,
        tenant_id: uuid.UUID,
        partner_code: str,
        partner_name: str,
        total_amount: str,
        currency: str,
        source_event_id: uuid.UUID,
    ) -> CreditBillSourceProjectionDocument:
        now = datetime.now(UTC)
        doc = await CreditBillSourceProjectionDocument.find_one({"source_id": source_id})
        if doc is None:
            doc = CreditBillSourceProjectionDocument(
                source_type=source_type,
                source_id=source_id,
                doc_number=doc_number,
                tenant_id=tenant_id,
                partner_code=partner_code,
                partner_name=partner_name,
                total_amount=total_amount,
                currency=currency,
                source_event_id=source_event_id,
                synced_at=now,
            )
            await doc.insert()
        else:
            doc.doc_number = doc_number
            doc.partner_code = partner_code
            doc.partner_name = partner_name
            doc.total_amount = total_amount
            doc.currency = currency
            doc.source_event_id = source_event_id
            doc.synced_at = now
            doc.updated_at = now
            await doc.save()
        return doc

    async def list_partners(
        self, tenant_id: uuid.UUID
    ) -> list[CreditBillPartnerProjectionDocument]:
        return (
            await CreditBillPartnerProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )

    async def list_sources(self, tenant_id: uuid.UUID) -> list[CreditBillSourceProjectionDocument]:
        return (
            await CreditBillSourceProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )
