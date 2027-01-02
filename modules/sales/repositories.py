"""Repositories scoped strictly to sales PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.sales.models_mongo import (
    SalesCustomerProjectionDocument,
    SalesItemProjectionDocument,
    SalesOrderDetailsDocument,
    SalesWonDealDocument,
)
from modules.sales.models_pg import SalesOrder


class SalesOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, order: SalesOrder) -> SalesOrder:
        self._session.add(order)
        await self._session.flush()
        return order

    async def get_by_id(self, tenant_id: uuid.UUID, order_id: uuid.UUID) -> SalesOrder | None:
        stmt = select(SalesOrder).where(
            SalesOrder.tenant_id == tenant_id,
            SalesOrder.id == order_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[SalesOrder]:
        stmt = (
            select(SalesOrder)
            .where(SalesOrder.tenant_id == tenant_id)
            .order_by(SalesOrder.order_date.desc(), SalesOrder.created_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SalesProjectionRepository:
    """MongoDB repositories for event-synced master data projections and order details."""

    async def upsert_item_projection(
        self,
        *,
        item_id: uuid.UUID,
        tenant_id: uuid.UUID,
        sku: str,
        name: str,
        item_type: str,
        base_price: str,
        currency: str,
        source_event_id: uuid.UUID,
    ) -> SalesItemProjectionDocument:
        now = datetime.now(UTC)
        doc = await SalesItemProjectionDocument.find_one({"item_id": item_id})
        if doc is None:
            doc = SalesItemProjectionDocument(
                item_id=item_id,
                tenant_id=tenant_id,
                sku=sku,
                name=name,
                item_type=item_type,
                base_price=base_price,
                currency=currency,
                source_event_id=source_event_id,
                synced_at=now,
            )
            await doc.insert()
        else:
            doc.sku = sku
            doc.name = name
            doc.item_type = item_type
            doc.base_price = base_price
            doc.currency = currency
            doc.source_event_id = source_event_id
            doc.synced_at = now
            doc.updated_at = now
            await doc.save()
        return doc

    async def upsert_customer_projection(
        self,
        *,
        partner_id: uuid.UUID,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        partner_type: str,
        source_event_id: uuid.UUID,
    ) -> SalesCustomerProjectionDocument:
        now = datetime.now(UTC)
        doc = await SalesCustomerProjectionDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = SalesCustomerProjectionDocument(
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

    async def upsert_order_details(
        self,
        *,
        order_id: uuid.UUID,
        tenant_id: uuid.UUID,
        notes: str,
        metadata: dict[str, Any],
    ) -> SalesOrderDetailsDocument:
        doc = await SalesOrderDetailsDocument.find_one({"order_id": order_id})
        if doc is None:
            doc = SalesOrderDetailsDocument(
                order_id=order_id,
                tenant_id=tenant_id,
                notes=notes,
                metadata=metadata,
            )
            await doc.insert()
        else:
            doc.notes = notes
            doc.metadata = metadata
            doc.updated_at = datetime.now(UTC)
            await doc.save()
        return doc

    async def get_details_by_order_ids(
        self, order_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, SalesOrderDetailsDocument]:
        if not order_ids:
            return {}
        docs = await SalesOrderDetailsDocument.find({"order_id": {"$in": order_ids}}).to_list()
        return {d.order_id: d for d in docs}

    async def list_items(self, tenant_id: uuid.UUID) -> list[SalesItemProjectionDocument]:
        return (
            await SalesItemProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )

    async def upsert_won_deal(
        self,
        *,
        lead_id: uuid.UUID,
        tenant_id: uuid.UUID,
        lead_number: str,
        company_name: str,
        contact_name: str,
        expected_value: str,
        currency: str,
        partner_code: str | None,
        source_event_id: uuid.UUID,
    ) -> SalesWonDealDocument:
        now = datetime.now(UTC)
        doc = await SalesWonDealDocument.find_one({"lead_id": lead_id})
        if doc is None:
            doc = SalesWonDealDocument(
                lead_id=lead_id,
                tenant_id=tenant_id,
                lead_number=lead_number,
                company_name=company_name,
                contact_name=contact_name,
                expected_value=expected_value,
                currency=currency,
                partner_code=partner_code,
                source_event_id=source_event_id,
                synced_at=now,
            )
            await doc.insert()
        else:
            doc.company_name = company_name
            doc.expected_value = expected_value
            doc.partner_code = partner_code
            doc.source_event_id = source_event_id
            doc.synced_at = now
            doc.updated_at = now
            await doc.save()
        return doc

    async def list_won_deals(self, tenant_id: uuid.UUID) -> list[SalesWonDealDocument]:
        return (
            await SalesWonDealDocument.find({"tenant_id": tenant_id}).sort("-synced_at").to_list()
        )

    async def list_customers(self, tenant_id: uuid.UUID) -> list[SalesCustomerProjectionDocument]:
        return (
            await SalesCustomerProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )
