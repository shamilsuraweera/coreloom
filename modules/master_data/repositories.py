"""Repositories scoped strictly to master_data PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.master_data.models_mongo import ItemAttributesDocument, PartnerProfileDocument
from modules.master_data.models_pg import MasterItem, MasterPartner


class MasterItemRepository:
    """PostgreSQL + MongoDB persistence for catalog items."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, item: MasterItem) -> MasterItem:
        self._session.add(item)
        await self._session.flush()
        return item

    async def get_by_id(self, tenant_id: uuid.UUID, item_id: uuid.UUID) -> MasterItem | None:
        stmt = select(MasterItem).where(
            MasterItem.tenant_id == tenant_id,
            MasterItem.id == item_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[MasterItem]:
        stmt = (
            select(MasterItem)
            .where(MasterItem.tenant_id == tenant_id)
            .order_by(MasterItem.created_at.desc(), MasterItem.id.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class MasterItemAttributesRepository:
    """MongoDB persistence for dynamic item attributes."""

    async def upsert(
        self,
        *,
        tenant_id: uuid.UUID,
        item_id: uuid.UUID,
        attributes: dict[str, Any],
        tags: list[str],
    ) -> ItemAttributesDocument:
        doc = await ItemAttributesDocument.find_one({"item_id": item_id})
        if doc is None:
            doc = ItemAttributesDocument(
                item_id=item_id,
                tenant_id=tenant_id,
                attributes=attributes,
                tags=tags,
            )
            await doc.insert()
        else:
            doc.attributes = attributes
            doc.tags = tags
            doc.updated_at = datetime.now(UTC)
            await doc.save()
        return doc

    async def get_by_item_ids(
        self,
        item_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, ItemAttributesDocument]:
        if not item_ids:
            return {}
        docs = await ItemAttributesDocument.find({"item_id": {"$in": item_ids}}).to_list()
        return {doc.item_id: doc for doc in docs}


class MasterPartnerRepository:
    """PostgreSQL persistence for master business partners."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, partner: MasterPartner) -> MasterPartner:
        self._session.add(partner)
        await self._session.flush()
        return partner

    async def get_by_code(self, tenant_id: uuid.UUID, code: str) -> MasterPartner | None:
        stmt = select(MasterPartner).where(
            MasterPartner.tenant_id == tenant_id,
            MasterPartner.code == code,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(
        self,
        tenant_id: uuid.UUID,
        *,
        limit: int = 200,
    ) -> list[MasterPartner]:
        stmt = (
            select(MasterPartner)
            .where(MasterPartner.tenant_id == tenant_id)
            .order_by(MasterPartner.created_at.desc(), MasterPartner.id.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class MasterPartnerProfileRepository:
    """MongoDB persistence for flexible partner profiles."""

    async def upsert(
        self,
        *,
        tenant_id: uuid.UUID,
        partner_id: uuid.UUID,
        attributes: dict[str, Any],
        tags: list[str],
    ) -> PartnerProfileDocument:
        doc = await PartnerProfileDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = PartnerProfileDocument(
                partner_id=partner_id,
                tenant_id=tenant_id,
                attributes=attributes,
                tags=tags,
            )
            await doc.insert()
        else:
            doc.attributes = attributes
            doc.tags = tags
            doc.updated_at = datetime.now(UTC)
            await doc.save()
        return doc

    async def get_by_partner_ids(
        self,
        partner_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, PartnerProfileDocument]:
        if not partner_ids:
            return {}
        docs = await PartnerProfileDocument.find({"partner_id": {"$in": partner_ids}}).to_list()
        return {doc.partner_id: doc for doc in docs}
