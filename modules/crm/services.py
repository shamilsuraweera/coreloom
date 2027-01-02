"""Domain services for CRM pipeline, MongoDB activity timelines, and event sync."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.crm.models_pg import CrmLead
from modules.crm.repositories import CrmLeadRepository, CrmMongoRepository
from modules.crm.schemas import (
    ActivityCreate,
    ActivityEntryRead,
    ActivityType,
    CrmOrderProjectionRead,
    CrmPartnerProjectionRead,
    LeadCreate,
    LeadRead,
    LeadSource,
    LeadStage,
    LeadStageUpdate,
)

LEAD_WON = "crm.lead.won"


def _to_lead_read(lead: CrmLead, *, activity_count: int = 0) -> LeadRead:
    return LeadRead(
        id=lead.id,
        tenant_id=lead.tenant_id,
        lead_number=lead.lead_number,
        company_name=lead.company_name,
        contact_name=lead.contact_name,
        email=lead.email,
        phone=lead.phone,
        source=cast(LeadSource, lead.source),
        stage=cast(LeadStage, lead.stage),
        expected_value=lead.expected_value,
        currency=lead.currency,
        partner_id=lead.partner_id,
        partner_code=lead.partner_code,
        activity_count=activity_count,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    )


class CrmService:
    """Coordinates PostgreSQL leads, outbox events, Mongo timelines, and projections."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._mongo = CrmMongoRepository()
        self._audit = AuditService()

    async def create_lead(
        self,
        *,
        tenant_id: uuid.UUID,
        data: LeadCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> LeadRead:
        async with self._pg.session() as session, session.begin():
            lead = CrmLead(
                tenant_id=tenant_id,
                lead_number=data.lead_number,
                company_name=data.company_name,
                contact_name=data.contact_name,
                email=data.email,
                phone=data.phone,
                source=data.source,
                stage="new",
                expected_value=data.expected_value,
                currency=data.currency,
                partner_id=data.partner_id,
                partner_code=data.partner_code,
                created_by=actor.user_id if actor else None,
            )
            await CrmLeadRepository(session).add(lead)

        activity_count = 0
        if data.initial_note.strip():
            doc = await self._mongo.append_activity(
                tenant_id=tenant_id,
                lead_id=lead.id,
                activity_type="note",
                summary=data.initial_note.strip(),
                actor_email=actor.email if actor else None,
            )
            activity_count = len(doc.entries)

        if record_audit:
            await self._audit.record(
                module="crm",
                action="lead.created",
                resource_type="crm_lead",
                resource_id=lead.id,
                summary=f"Created lead {lead.lead_number} — {lead.company_name}",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "lead_number": lead.lead_number,
                    "company_name": lead.company_name,
                    "stage": lead.stage,
                    "expected_value": str(lead.expected_value),
                },
            )

        return _to_lead_read(lead, activity_count=activity_count)

    async def update_stage(
        self,
        *,
        tenant_id: uuid.UUID,
        lead_id: uuid.UUID,
        data: LeadStageUpdate,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> LeadRead:
        """Advance lead stage; emit `crm.lead.won` atomically when transitioning to `won`."""
        async with self._pg.session() as session, session.begin():
            lead = await CrmLeadRepository(session).get_by_id(tenant_id, lead_id)
            if lead is None:
                raise LookupError(f"Lead '{lead_id}' not found.")
            previous_stage = lead.stage
            lead.stage = data.stage
            await session.flush()

            if data.stage == "won" and previous_stage != "won":
                event = DomainEvent(
                    event_type=LEAD_WON,
                    aggregate_type="crm_lead",
                    aggregate_id=lead.id,
                    tenant_id=tenant_id,
                    payload={
                        "lead_id": str(lead.id),
                        "tenant_id": str(tenant_id),
                        "lead_number": lead.lead_number,
                        "company_name": lead.company_name,
                        "contact_name": lead.contact_name,
                        "expected_value": str(lead.expected_value),
                        "currency": lead.currency,
                        "partner_id": str(lead.partner_id) if lead.partner_id else None,
                        "partner_code": lead.partner_code,
                    },
                )
                await enqueue_event(session, event, notify=notify)

        summary = f"Stage changed: {previous_stage} → {data.stage}"
        if data.note.strip():
            summary = f"{summary} ({data.note.strip()})"

        doc = await self._mongo.append_activity(
            tenant_id=tenant_id,
            lead_id=lead.id,
            activity_type="stage_change",
            summary=summary,
            actor_email=actor.email if actor else None,
            metadata={"from": previous_stage, "to": data.stage},
        )

        if record_audit:
            await self._audit.record(
                module="crm",
                action="lead.stage_changed",
                resource_type="crm_lead",
                resource_id=lead.id,
                summary=f"{lead.lead_number}: {previous_stage} → {data.stage}",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                before_snapshot={"stage": previous_stage},
                after_snapshot={"stage": data.stage},
            )

        return _to_lead_read(lead, activity_count=len(doc.entries))

    async def add_activity(
        self,
        *,
        tenant_id: uuid.UUID,
        lead_id: uuid.UUID,
        data: ActivityCreate,
        actor: AuthenticatedUser | None = None,
    ) -> list[ActivityEntryRead]:
        async with self._pg.session() as session:
            lead = await CrmLeadRepository(session).get_by_id(tenant_id, lead_id)
            if lead is None:
                raise LookupError(f"Lead '{lead_id}' not found.")

        doc = await self._mongo.append_activity(
            tenant_id=tenant_id,
            lead_id=lead_id,
            activity_type=data.activity_type,
            summary=data.summary,
            actor_email=actor.email if actor else None,
            metadata=data.metadata,
        )
        return self._format_entries(doc.entries)

    async def get_timeline(
        self, tenant_id: uuid.UUID, lead_id: uuid.UUID
    ) -> list[ActivityEntryRead]:
        async with self._pg.session() as session:
            lead = await CrmLeadRepository(session).get_by_id(tenant_id, lead_id)
            if lead is None:
                raise LookupError(f"Lead '{lead_id}' not found.")
        doc = await self._mongo.get_timeline(lead_id)
        if doc is None:
            return []
        return self._format_entries(doc.entries)

    @staticmethod
    def _format_entries(raw_entries: list[dict[str, object]]) -> list[ActivityEntryRead]:
        result: list[ActivityEntryRead] = []
        for entry in reversed(raw_entries):
            result.append(
                ActivityEntryRead(
                    activity_id=uuid.UUID(str(entry["activity_id"])),
                    activity_type=cast(ActivityType, entry["activity_type"]),
                    summary=str(entry["summary"]),
                    actor_email=str(entry["actor_email"]) if entry.get("actor_email") else None,
                    occurred_at=datetime.fromisoformat(str(entry["occurred_at"])),
                    metadata=dict(entry.get("metadata") or {}),  # type: ignore[arg-type]
                )
            )
        return result

    async def list_leads(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[LeadRead]:
        async with self._pg.session() as session:
            leads = await CrmLeadRepository(session).list_for_tenant(tenant_id, limit=limit)
        counts = await self._mongo.get_activity_counts([lead.id for lead in leads])
        return [_to_lead_read(lead, activity_count=counts.get(lead.id, 0)) for lead in leads]

    async def sync_partner_projection(self, event: DomainEvent) -> None:
        """Project `master_data.partner.created` (customer/both) into CRM MongoDB."""
        p = event.payload
        partner_type = str(p.get("partner_type", "customer"))
        if partner_type == "vendor":
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._mongo.upsert_partner_projection(
            partner_id=uuid.UUID(str(p["partner_id"])),
            tenant_id=tenant_id,
            code=str(p["code"]),
            name=str(p["name"]),
            partner_type=partner_type,
            source_event_id=event.event_id,
        )

    async def sync_sales_order_invoiced(self, event: DomainEvent) -> None:
        """Track invoiced order revenue and append timeline events on linked leads."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        customer_id = uuid.UUID(str(p["customer_id"]))
        order_number = str(p["order_number"])
        currency = str(p.get("currency", "USD"))
        total_amount = str(p["total_amount"])

        await self._mongo.upsert_order_projection(
            order_id=uuid.UUID(str(p["order_id"])),
            tenant_id=tenant_id,
            order_number=order_number,
            customer_id=customer_id,
            customer_code=str(p["customer_code"]),
            customer_name=str(p["customer_name"]),
            total_amount=total_amount,
            currency=currency,
            source_event_id=event.event_id,
        )

        # Append a timeline event to any CRM lead linked to this customer
        async with self._pg.session() as session:
            linked_leads = await CrmLeadRepository(session).list_by_partner(tenant_id, customer_id)
        for lead in linked_leads:
            await self._mongo.append_activity(
                tenant_id=tenant_id,
                lead_id=lead.id,
                activity_type="sale_invoiced",
                summary=f"Sales order {order_number} invoiced ({currency} {total_amount})",
                actor_email="system@coreloom",
                metadata={"order_number": order_number, "total_amount": total_amount},
                idempotency_key=f"sale_invoiced:{event.event_id}",
            )

    async def list_partner_projections(
        self, tenant_id: uuid.UUID
    ) -> list[CrmPartnerProjectionRead]:
        docs = await self._mongo.list_partners(tenant_id)
        return [
            CrmPartnerProjectionRead(
                partner_id=d.partner_id,
                code=d.code,
                name=d.name,
                partner_type=d.partner_type,
                synced_at=d.synced_at,
            )
            for d in docs
        ]

    async def list_order_projections(self, tenant_id: uuid.UUID) -> list[CrmOrderProjectionRead]:
        docs = await self._mongo.list_orders(tenant_id)
        return [
            CrmOrderProjectionRead(
                order_id=d.order_id,
                order_number=d.order_number,
                customer_id=d.customer_id,
                customer_code=d.customer_code,
                customer_name=d.customer_name,
                total_amount=d.total_amount,
                currency=d.currency,
                synced_at=d.synced_at,
            )
            for d in docs
        ]
