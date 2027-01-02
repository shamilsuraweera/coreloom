"""Repositories scoped strictly to purchasing PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.purchasing.models_mongo import (
    PurchaseItemProjectionDocument,
    PurchaseOrderDetailsDocument,
    PurchaseReorderAlertDocument,
    PurchaseVendorProjectionDocument,
)
from modules.purchasing.models_pg import PurchaseOrder


class PurchaseOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, order: PurchaseOrder) -> PurchaseOrder:
        self._session.add(order)
        await self._session.flush()
        return order

    async def get_by_id(
        self,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> PurchaseOrder | None:
        stmt = select(PurchaseOrder).where(
            PurchaseOrder.tenant_id == tenant_id,
            PurchaseOrder.id == order_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[PurchaseOrder]:
        stmt = (
            select(PurchaseOrder)
            .where(PurchaseOrder.tenant_id == tenant_id)
            .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.created_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class PurchasingMongoRepository:
    """MongoDB persistence for projections and flexible PO details."""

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
    ) -> PurchaseItemProjectionDocument:
        now = datetime.now(UTC)
        doc = await PurchaseItemProjectionDocument.find_one({"item_id": item_id})
        if doc is None:
            doc = PurchaseItemProjectionDocument(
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

    async def upsert_vendor_projection(
        self,
        *,
        partner_id: uuid.UUID,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        partner_type: str,
        source_event_id: uuid.UUID,
    ) -> PurchaseVendorProjectionDocument:
        now = datetime.now(UTC)
        doc = await PurchaseVendorProjectionDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = PurchaseVendorProjectionDocument(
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
    ) -> PurchaseOrderDetailsDocument:
        doc = await PurchaseOrderDetailsDocument.find_one({"order_id": order_id})
        if doc is None:
            doc = PurchaseOrderDetailsDocument(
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
    ) -> dict[uuid.UUID, PurchaseOrderDetailsDocument]:
        if not order_ids:
            return {}
        docs = await PurchaseOrderDetailsDocument.find({"order_id": {"$in": order_ids}}).to_list()
        return {d.order_id: d for d in docs}

    async def list_items(self, tenant_id: uuid.UUID) -> list[PurchaseItemProjectionDocument]:
        return (
            await PurchaseItemProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )

    async def upsert_reorder_alert(
        self,
        *,
        item_id: uuid.UUID,
        tenant_id: uuid.UUID,
        sku: str,
        name: str,
        on_hand: str,
        reorder_level: str,
        source_event_id: uuid.UUID,
    ) -> PurchaseReorderAlertDocument:
        now = datetime.now(UTC)
        doc = await PurchaseReorderAlertDocument.find_one({"item_id": item_id, "resolved": False})
        if doc is None:
            doc = PurchaseReorderAlertDocument(
                item_id=item_id,
                tenant_id=tenant_id,
                sku=sku,
                name=name,
                on_hand=on_hand,
                reorder_level=reorder_level,
                resolved=False,
                source_event_id=source_event_id,
                updated_at=now,
            )
            await doc.insert()
        else:
            doc.on_hand = on_hand
            doc.reorder_level = reorder_level
            doc.source_event_id = source_event_id
            doc.updated_at = now
            await doc.save()
        return doc

    async def resolve_reorder_alerts(self, *, item_id: uuid.UUID, on_hand: str) -> int:
        docs = await PurchaseReorderAlertDocument.find(
            {"item_id": item_id, "resolved": False}
        ).to_list()
        now = datetime.now(UTC)
        for doc in docs:
            doc.on_hand = on_hand
            doc.resolved = True
            doc.updated_at = now
            await doc.save()
        return len(docs)

    async def list_reorder_alerts(
        self, tenant_id: uuid.UUID, *, include_resolved: bool = False
    ) -> list[PurchaseReorderAlertDocument]:
        query = {"tenant_id": tenant_id}
        if not include_resolved:
            query["resolved"] = False
        return await PurchaseReorderAlertDocument.find(query).sort("-updated_at").to_list()

    async def list_vendors(self, tenant_id: uuid.UUID) -> list[PurchaseVendorProjectionDocument]:
        return (
            await PurchaseVendorProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .to_list()
        )
