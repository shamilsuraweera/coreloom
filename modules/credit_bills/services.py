"""Domain services for vendor credit bills, customer credit notes, and source projections."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.credit_bills.models_mongo import CreditBillDetailsDocument
from modules.credit_bills.models_pg import CreditBill
from modules.credit_bills.repositories import CreditBillMongoRepository, CreditBillRepository
from modules.credit_bills.schemas import (
    CreditBillCreate,
    CreditBillRead,
    CreditBillStatus,
    CreditBillType,
    PartnerOptionRead,
    SourceDocOptionRead,
)

CREDIT_BILL_ISSUED = "credit_bills.bill.issued"
CREDIT_BILL_REFUNDED = "credit_bills.bill.refunded"


def _to_read(bill: CreditBill, details: CreditBillDetailsDocument | None) -> CreditBillRead:
    return CreditBillRead(
        id=bill.id,
        tenant_id=bill.tenant_id,
        credit_number=bill.credit_number,
        bill_type=cast(CreditBillType, bill.bill_type),
        partner_id=bill.partner_id,
        partner_code=bill.partner_code,
        partner_name=bill.partner_name,
        reference_doc=bill.reference_doc,
        reason=bill.reason,
        bill_date=bill.bill_date,
        amount=bill.amount,
        tax_amount=bill.tax_amount,
        total_amount=bill.total_amount,
        currency=bill.currency,
        status=cast(CreditBillStatus, bill.status),
        issued_at=bill.issued_at,
        refunded_at=bill.refunded_at,
        notes=details.notes if details else "",
        attachment_ref=details.attachment_ref if details else "",
        tags=list(details.tags) if details else [],
        line_breakdown=list(details.line_breakdown) if details else [],
        created_at=bill.created_at,
    )


class CreditBillsService:
    """Coordinates credit bills, Mongo details/projections, audit logs, and outbox events."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._mongo = CreditBillMongoRepository()
        self._audit = AuditService()

    async def create_bill(
        self,
        *,
        tenant_id: uuid.UUID,
        data: CreditBillCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> CreditBillRead:
        total_amount = data.total_amount
        async with self._pg.session() as session, session.begin():
            bill = CreditBill(
                tenant_id=tenant_id,
                credit_number=data.credit_number,
                bill_type=data.bill_type,
                partner_id=data.partner_id,
                partner_code=data.partner_code,
                partner_name=data.partner_name,
                reference_doc=data.reference_doc,
                reason=data.reason,
                bill_date=data.bill_date,
                amount=data.amount,
                tax_amount=data.tax_amount,
                total_amount=total_amount,
                currency=data.currency,
                status="draft",
                created_by=actor.user_id if actor else None,
            )
            await CreditBillRepository(session).add(bill)

        details = await self._mongo.upsert_details(
            tenant_id=tenant_id,
            credit_bill_id=bill.id,
            notes=data.notes,
            attachment_ref=data.attachment_ref,
            tags=data.tags,
            line_breakdown=data.line_breakdown,
            metadata=data.metadata,
        )

        if record_audit:
            await self._audit.record(
                module="credit_bills",
                action="bill.created",
                resource_type="credit_bill",
                resource_id=bill.id,
                summary=(
                    f"Created {bill.bill_type} {bill.credit_number} "
                    f"({bill.currency} {total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "credit_number": bill.credit_number,
                    "bill_type": bill.bill_type,
                    "reference_doc": bill.reference_doc,
                    "total_amount": str(total_amount),
                },
            )

        return _to_read(bill, details)

    async def issue_bill(
        self,
        *,
        tenant_id: uuid.UUID,
        bill_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> CreditBillRead:
        """Atomically issue a draft credit bill and emit `credit_bills.bill.issued`."""
        async with self._pg.session() as session, session.begin():
            bill = await CreditBillRepository(session).get_by_id(
                tenant_id, bill_id, for_update=True
            )
            if bill is None:
                raise LookupError(f"Credit bill '{bill_id}' not found.")
            if bill.status != "draft":
                raise ValueError(f"Only draft credit bills can be issued (got '{bill.status}').")

            bill.status = "issued"
            bill.issued_at = datetime.now(UTC)
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=CREDIT_BILL_ISSUED,
                    aggregate_type="credit_bill",
                    aggregate_id=bill.id,
                    tenant_id=tenant_id,
                    payload={
                        "credit_bill_id": str(bill.id),
                        "tenant_id": str(tenant_id),
                        "credit_number": bill.credit_number,
                        "bill_type": bill.bill_type,
                        "bill_date": bill.bill_date.isoformat(),
                        "partner_code": bill.partner_code,
                        "partner_name": bill.partner_name,
                        "reference_doc": bill.reference_doc,
                        "reason": bill.reason,
                        "total_amount": str(bill.total_amount),
                        "currency": bill.currency,
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="credit_bills",
                action="bill.issued",
                resource_type="credit_bill",
                resource_id=bill.id,
                summary=(
                    f"Issued {bill.bill_type} {bill.credit_number} "
                    f"({bill.currency} {bill.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "issued", "bill_type": bill.bill_type},
            )

        details_map = await self._mongo.get_details_by_ids([bill.id])
        return _to_read(bill, details_map.get(bill.id))

    async def refund_bill(
        self,
        *,
        tenant_id: uuid.UUID,
        bill_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> CreditBillRead:
        """Atomically record cash refund settlement and emit `credit_bills.bill.refunded`."""
        async with self._pg.session() as session, session.begin():
            bill = await CreditBillRepository(session).get_by_id(
                tenant_id, bill_id, for_update=True
            )
            if bill is None:
                raise LookupError(f"Credit bill '{bill_id}' not found.")
            if bill.status != "issued":
                raise ValueError(f"Only issued credit bills can be refunded (got '{bill.status}').")

            bill.status = "refunded"
            bill.refunded_at = datetime.now(UTC)
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=CREDIT_BILL_REFUNDED,
                    aggregate_type="credit_bill",
                    aggregate_id=bill.id,
                    tenant_id=tenant_id,
                    payload={
                        "credit_bill_id": str(bill.id),
                        "tenant_id": str(tenant_id),
                        "credit_number": bill.credit_number,
                        "bill_type": bill.bill_type,
                        "refund_date": bill.refunded_at.date().isoformat(),
                        "partner_code": bill.partner_code,
                        "partner_name": bill.partner_name,
                        "total_amount": str(bill.total_amount),
                        "currency": bill.currency,
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="credit_bills",
                action="bill.refunded",
                resource_type="credit_bill",
                resource_id=bill.id,
                summary=(
                    f"Refunded {bill.credit_number} ({bill.currency} {bill.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "refunded", "total_amount": str(bill.total_amount)},
            )

        details_map = await self._mongo.get_details_by_ids([bill.id])
        return _to_read(bill, details_map.get(bill.id))

    async def list_bills(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[CreditBillRead]:
        async with self._pg.session() as session:
            bills = await CreditBillRepository(session).list_for_tenant(tenant_id, limit=limit)
        details_map = await self._mongo.get_details_by_ids([b.id for b in bills])
        return [_to_read(b, details_map.get(b.id)) for b in bills]

    async def sync_partner_projection(self, event: DomainEvent) -> None:
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._mongo.upsert_partner_projection(
            partner_id=uuid.UUID(str(p["partner_id"])),
            tenant_id=tenant_id,
            code=str(p["code"]),
            name=str(p["name"]),
            partner_type=str(p.get("partner_type", "customer")),
            source_event_id=event.event_id,
        )

    async def sync_source_doc(self, event: DomainEvent, *, source_type: str) -> None:
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        if source_type == "sales_invoice":
            source_id = uuid.UUID(str(p["order_id"]))
            doc_number = str(p["order_number"])
            partner_code = str(p.get("customer_code", ""))
            partner_name = str(p.get("customer_name", ""))
        elif source_type == "purchase_bill":
            source_id = uuid.UUID(str(p["order_id"]))
            doc_number = str(p["po_number"])
            partner_code = str(p.get("vendor_code", ""))
            partner_name = str(p.get("vendor_name", ""))
        else:
            source_id = uuid.UUID(str(p["expense_id"]))
            doc_number = str(p["expense_number"])
            partner_code = str(p.get("vendor_code") or "")
            partner_name = str(p.get("vendor_name") or "")

        await self._mongo.upsert_source_projection(
            source_type=source_type,
            source_id=source_id,
            doc_number=doc_number,
            tenant_id=tenant_id,
            partner_code=partner_code,
            partner_name=partner_name,
            total_amount=str(p["total_amount"]),
            currency=str(p.get("currency", "USD")),
            source_event_id=event.event_id,
        )

    async def list_partners(self, tenant_id: uuid.UUID) -> list[PartnerOptionRead]:
        docs = await self._mongo.list_partners(tenant_id)
        return [
            PartnerOptionRead(
                partner_id=d.partner_id,
                code=d.code,
                name=d.name,
                partner_type=d.partner_type,
                synced_at=d.synced_at,
            )
            for d in docs
        ]

    async def list_source_docs(self, tenant_id: uuid.UUID) -> list[SourceDocOptionRead]:
        docs = await self._mongo.list_sources(tenant_id)
        return [
            SourceDocOptionRead(
                source_type=d.source_type,
                doc_number=d.doc_number,
                partner_code=d.partner_code,
                partner_name=d.partner_name,
                total_amount=d.total_amount,
                currency=d.currency,
                synced_at=d.synced_at,
            )
            for d in docs
        ]
