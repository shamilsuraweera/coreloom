"""Domain services for master_data (atomic PG + outbox, Mongo attributes, audit log)."""

from __future__ import annotations

import uuid
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.master_data.models_pg import MasterItem, MasterPartner
from modules.master_data.repositories import (
    MasterItemAttributesRepository,
    MasterItemRepository,
    MasterPartnerProfileRepository,
    MasterPartnerRepository,
)
from modules.master_data.schemas import (
    ItemCreate,
    ItemRead,
    ItemType,
    PartnerCreate,
    PartnerRead,
    PartnerType,
)

ITEM_CREATED = "master_data.item.created"
PARTNER_CREATED = "master_data.partner.created"


class MasterDataService:
    """Coordinates PostgreSQL master records, outbox events, Mongo attributes, and audit logs."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._item_attrs_repo = MasterItemAttributesRepository()
        self._partner_profiles_repo = MasterPartnerProfileRepository()
        self._audit = AuditService()

    async def create_item(
        self,
        *,
        tenant_id: uuid.UUID,
        data: ItemCreate,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> ItemRead:
        """Create an item atomically with its outbox event, then save Mongo attributes & audit."""
        async with self._pg.session() as session, session.begin():
            repo = MasterItemRepository(session)
            item = MasterItem(
                tenant_id=tenant_id,
                sku=data.sku,
                name=data.name,
                item_type=data.item_type,
                unit_of_measure=data.unit_of_measure,
                base_price=data.base_price,
                currency=data.currency,
            )
            await repo.add(item)

            event = DomainEvent(
                event_type=ITEM_CREATED,
                aggregate_type="item",
                aggregate_id=item.id,
                tenant_id=tenant_id,
                payload={
                    "item_id": str(item.id),
                    "tenant_id": str(tenant_id),
                    "sku": item.sku,
                    "name": item.name,
                    "item_type": item.item_type,
                    "unit_of_measure": item.unit_of_measure,
                    "base_price": str(item.base_price),
                    "currency": item.currency,
                },
            )
            await enqueue_event(session, event, notify=notify)

        attrs_doc = await self._item_attrs_repo.upsert(
            tenant_id=tenant_id,
            item_id=item.id,
            attributes=data.attributes,
            tags=data.tags,
        )

        if record_audit:
            await self._audit.record(
                module="master_data",
                action="item.created",
                resource_type="item",
                resource_id=item.id,
                summary=f"Created item {item.sku} — {item.name}",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "sku": item.sku,
                    "name": item.name,
                    "item_type": item.item_type,
                    "base_price": str(item.base_price),
                    "currency": item.currency,
                    "attributes": attrs_doc.attributes,
                    "tags": attrs_doc.tags,
                },
            )

        return ItemRead(
            id=item.id,
            tenant_id=item.tenant_id,
            sku=item.sku,
            name=item.name,
            item_type=cast(ItemType, item.item_type),
            unit_of_measure=item.unit_of_measure,
            base_price=item.base_price,
            currency=item.currency,
            is_active=item.is_active,
            attributes=attrs_doc.attributes,
            tags=attrs_doc.tags,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )

    async def list_items(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[ItemRead]:
        """List catalog items enriched with their MongoDB dynamic attributes."""
        async with self._pg.session() as session:
            items = await MasterItemRepository(session).list_for_tenant(tenant_id, limit=limit)
        attrs_map = await self._item_attrs_repo.get_by_item_ids([i.id for i in items])
        return [
            ItemRead(
                id=item.id,
                tenant_id=item.tenant_id,
                sku=item.sku,
                name=item.name,
                item_type=cast(ItemType, item.item_type),
                unit_of_measure=item.unit_of_measure,
                base_price=item.base_price,
                currency=item.currency,
                is_active=item.is_active,
                attributes=attrs_map[item.id].attributes if item.id in attrs_map else {},
                tags=attrs_map[item.id].tags if item.id in attrs_map else [],
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
            for item in items
        ]

    async def create_partner(
        self,
        *,
        tenant_id: uuid.UUID,
        data: PartnerCreate,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> PartnerRead:
        """Create a partner atomically with its outbox event, then save Mongo profile & audit."""
        async with self._pg.session() as session, session.begin():
            repo = MasterPartnerRepository(session)
            partner = MasterPartner(
                tenant_id=tenant_id,
                code=data.code,
                name=data.name,
                partner_type=data.partner_type,
                email=data.email,
                tax_id=data.tax_id,
            )
            await repo.add(partner)

            event = DomainEvent(
                event_type=PARTNER_CREATED,
                aggregate_type="partner",
                aggregate_id=partner.id,
                tenant_id=tenant_id,
                payload={
                    "partner_id": str(partner.id),
                    "tenant_id": str(tenant_id),
                    "code": partner.code,
                    "name": partner.name,
                    "partner_type": partner.partner_type,
                },
            )
            await enqueue_event(session, event, notify=notify)

        profile_doc = await self._partner_profiles_repo.upsert(
            tenant_id=tenant_id,
            partner_id=partner.id,
            attributes=data.attributes,
            tags=data.tags,
        )

        if record_audit:
            await self._audit.record(
                module="master_data",
                action="partner.created",
                resource_type="partner",
                resource_id=partner.id,
                summary=f"Created partner {partner.code} — {partner.name}",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "code": partner.code,
                    "name": partner.name,
                    "partner_type": partner.partner_type,
                    "attributes": profile_doc.attributes,
                    "tags": profile_doc.tags,
                },
            )

        return PartnerRead(
            id=partner.id,
            tenant_id=partner.tenant_id,
            code=partner.code,
            name=partner.name,
            partner_type=cast(PartnerType, partner.partner_type),
            email=partner.email,
            tax_id=partner.tax_id,
            is_active=partner.is_active,
            attributes=profile_doc.attributes,
            tags=profile_doc.tags,
            created_at=partner.created_at,
            updated_at=partner.updated_at,
        )

    async def ensure_customer_from_won_lead(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
    ) -> PartnerRead | None:
        """Auto-create a customer partner when an unlinked CRM lead is marked won."""
        p = event.payload
        if p.get("partner_id"):
            return None
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        lead_number = str(p["lead_number"]).strip().upper()
        code = f"C-{lead_number}"[:64]

        async with self._pg.session() as session:
            existing = await MasterPartnerRepository(session).get_by_code(tenant_id, code)
            if existing is not None:
                return None

        return await self.create_partner(
            tenant_id=tenant_id,
            data=PartnerCreate(
                code=code,
                name=str(p["company_name"]),
                partner_type="customer",
                tags=["from-crm"],
                attributes={"source_lead": lead_number},
            ),
            notify=notify,
        )

    async def list_partners(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[PartnerRead]:
        """List master partners enriched with MongoDB flexible profile attributes."""
        async with self._pg.session() as session:
            partners = await MasterPartnerRepository(session).list_for_tenant(
                tenant_id, limit=limit
            )
        profiles = await self._partner_profiles_repo.get_by_partner_ids([p.id for p in partners])
        return [
            PartnerRead(
                id=partner.id,
                tenant_id=partner.tenant_id,
                code=partner.code,
                name=partner.name,
                partner_type=cast(PartnerType, partner.partner_type),
                email=partner.email,
                tax_id=partner.tax_id,
                is_active=partner.is_active,
                attributes=profiles[partner.id].attributes if partner.id in profiles else {},
                tags=profiles[partner.id].tags if partner.id in profiles else [],
                created_at=partner.created_at,
                updated_at=partner.updated_at,
            )
            for partner in partners
        ]
