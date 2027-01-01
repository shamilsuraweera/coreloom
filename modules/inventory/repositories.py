"""Repositories scoped strictly to inventory PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.inventory.models_mongo import StockItemMetaDocument
from modules.inventory.models_pg import StockItem, StockMovement


class StockItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, item: StockItem) -> StockItem:
        self._session.add(item)
        await self._session.flush()
        return item

    async def get_by_item_id(
        self,
        tenant_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> StockItem | None:
        stmt = select(StockItem).where(
            StockItem.tenant_id == tenant_id,
            StockItem.item_id == item_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[StockItem]:
        stmt = (
            select(StockItem)
            .where(StockItem.tenant_id == tenant_id)
            .order_by(StockItem.sku.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class StockMovementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, movement: StockMovement) -> StockMovement:
        self._session.add(movement)
        await self._session.flush()
        return movement

    async def exists_for_reference(
        self,
        *,
        tenant_id: uuid.UUID,
        stock_item_id: uuid.UUID,
        movement_type: str,
        reference: str,
    ) -> bool:
        stmt = select(StockMovement.id).where(
            StockMovement.tenant_id == tenant_id,
            StockMovement.stock_item_id == stock_item_id,
            StockMovement.movement_type == movement_type,
            StockMovement.reference == reference,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def list_for_tenant(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[StockMovement]:
        stmt = (
            select(StockMovement)
            .where(StockMovement.tenant_id == tenant_id)
            .order_by(StockMovement.occurred_at.desc(), StockMovement.id.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class StockMetaRepository:
    """MongoDB persistence for warehouse, bin, and dynamic stock metadata."""

    async def upsert(
        self,
        *,
        tenant_id: uuid.UUID,
        item_id: uuid.UUID,
        warehouse: str = "MAIN",
        bin_location: str = "",
    ) -> StockItemMetaDocument:
        doc = await StockItemMetaDocument.find_one({"item_id": item_id})
        if doc is None:
            doc = StockItemMetaDocument(
                item_id=item_id,
                tenant_id=tenant_id,
                warehouse=warehouse,
                bin_location=bin_location,
            )
            await doc.insert()
        else:
            doc.warehouse = warehouse
            doc.bin_location = bin_location
            doc.updated_at = datetime.now(UTC)
            await doc.save()
        return doc

    async def get_by_item_ids(
        self, item_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, StockItemMetaDocument]:
        if not item_ids:
            return {}
        docs = await StockItemMetaDocument.find({"item_id": {"$in": item_ids}}).to_list()
        return {doc.item_id: doc for doc in docs}
