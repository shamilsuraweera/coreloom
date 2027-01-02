"""Repositories scoped strictly to crm PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.crm.models_mongo import (
    CrmActivityTimelineDocument,
    CrmOrderProjectionDocument,
    CrmPartnerProjectionDocument,
)
from modules.crm.models_pg import CrmLead


class CrmLeadRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, lead: CrmLead) -> CrmLead:
        self._session.add(lead)
        await self._session.flush()
        return lead

    async def get_by_id(self, tenant_id: uuid.UUID, lead_id: uuid.UUID) -> CrmLead | None:
        stmt = select(CrmLead).where(CrmLead.tenant_id == tenant_id, CrmLead.id == lead_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[CrmLead]:
        stmt = (
            select(CrmLead)
            .where(CrmLead.tenant_id == tenant_id)
            .order_by(CrmLead.created_at.desc(), CrmLead.id.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_by_partner(self, tenant_id: uuid.UUID, partner_id: uuid.UUID) -> list[CrmLead]:
        stmt = select(CrmLead).where(
            CrmLead.tenant_id == tenant_id,
            CrmLead.partner_id == partner_id,
        )
        return list((await self._session.execute(stmt)).scalars().all())


class CrmMongoRepository:
    """MongoDB persistence for activity timelines and event-synced projections."""

    async def append_activity(
        self,
        *,
        tenant_id: uuid.UUID,
        lead_id: uuid.UUID,
        activity_type: str,
        summary: str,
        actor_email: str | None = None,
        metadata: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> CrmActivityTimelineDocument:
        now = datetime.now(UTC)
        meta = dict(metadata or {})
        if idempotency_key:
            meta["idempotency_key"] = idempotency_key
        entry = {
            "activity_id": str(uuid.uuid7()),
            "activity_type": activity_type,
            "summary": summary,
            "actor_email": actor_email,
            "occurred_at": now.isoformat(),
            "metadata": meta,
        }
        doc = await CrmActivityTimelineDocument.find_one({"lead_id": lead_id})
        if doc is None:
            doc = CrmActivityTimelineDocument(
                lead_id=lead_id,
                tenant_id=tenant_id,
                entries=[entry],
            )
            await doc.insert()
        else:
            if idempotency_key and any(
                (e.get("metadata") or {}).get("idempotency_key") == idempotency_key
                for e in doc.entries
            ):
                return doc
            doc.entries.append(entry)
            doc.updated_at = now
            await doc.save()
        return doc

    async def get_timeline(self, lead_id: uuid.UUID) -> CrmActivityTimelineDocument | None:
        return await CrmActivityTimelineDocument.find_one({"lead_id": lead_id})

    async def get_activity_counts(self, lead_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        if not lead_ids:
            return {}
        docs = await CrmActivityTimelineDocument.find({"lead_id": {"$in": lead_ids}}).to_list()
        return {doc.lead_id: len(doc.entries) for doc in docs}

    async def upsert_partner_projection(
        self,
        *,
        partner_id: uuid.UUID,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        partner_type: str,
        source_event_id: uuid.UUID,
    ) -> CrmPartnerProjectionDocument:
        now = datetime.now(UTC)
        doc = await CrmPartnerProjectionDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = CrmPartnerProjectionDocument(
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

    async def upsert_order_projection(
        self,
        *,
        order_id: uuid.UUID,
        tenant_id: uuid.UUID,
        order_number: str,
        customer_id: uuid.UUID,
        customer_code: str,
        customer_name: str,
        total_amount: str,
        currency: str,
        source_event_id: uuid.UUID,
    ) -> CrmOrderProjectionDocument:
        now = datetime.now(UTC)
        doc = await CrmOrderProjectionDocument.find_one({"order_id": order_id})
        if doc is None:
            doc = CrmOrderProjectionDocument(
                order_id=order_id,
                tenant_id=tenant_id,
                order_number=order_number,
                customer_id=customer_id,
                customer_code=customer_code,
                customer_name=customer_name,
                total_amount=total_amount,
                currency=currency,
                source_event_id=source_event_id,
                synced_at=now,
            )
            await doc.insert()
        else:
            doc.order_number = order_number
            doc.customer_id = customer_id
            doc.customer_code = customer_code
            doc.customer_name = customer_name
            doc.total_amount = total_amount
            doc.currency = currency
            doc.source_event_id = source_event_id
            doc.synced_at = now
            doc.updated_at = now
            await doc.save()
        return doc

    async def list_partners(self, tenant_id: uuid.UUID) -> list[CrmPartnerProjectionDocument]:
        return (
            await CrmPartnerProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )

    async def list_orders(self, tenant_id: uuid.UUID) -> list[CrmOrderProjectionDocument]:
        return (
            await CrmOrderProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )
