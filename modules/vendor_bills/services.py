"""Domain services for unified vendor bills (standalone + PO sync + credit offsets)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.vendor_bills.models_mongo import VendorBillDetailsDocument
from modules.vendor_bills.models_pg import VendorBill, VendorBillPayment
from modules.vendor_bills.repositories import (
    VendorBillMongoRepository,
    VendorBillPaymentRepository,
    VendorBillRepository,
)
from modules.vendor_bills.schemas import (
    BillPaymentMethod,
    BillSourceType,
    BillStatus,
    VendorBillCreate,
    VendorBillPaymentInput,
    VendorBillPaymentRead,
    VendorBillRead,
    VendorBillVendorOption,
)

VENDOR_BILL_POSTED = "vendor_bills.bill.posted"
VENDOR_BILL_PAID = "vendor_bills.bill.paid"


def _compute_aging(status: str, due_date: date) -> tuple[bool, str]:
    if status in ("paid", "void"):
        return False, status
    if status == "draft":
        return False, "draft"
    delta_days = (date.today() - due_date).days
    if delta_days <= 0:
        return False, "current"
    if delta_days <= 30:
        return True, "1-30d"
    if delta_days <= 60:
        return True, "31-60d"
    return True, "60+d"


def _to_read(bill: VendorBill, details: VendorBillDetailsDocument | None) -> VendorBillRead:
    is_overdue, aging_bucket = _compute_aging(bill.status, bill.due_date)
    return VendorBillRead(
        id=bill.id,
        tenant_id=bill.tenant_id,
        bill_number=bill.bill_number,
        vendor_invoice_ref=bill.vendor_invoice_ref,
        source_type=cast(BillSourceType, bill.source_type),
        reference_doc=bill.reference_doc,
        vendor_id=bill.vendor_id,
        vendor_code=bill.vendor_code,
        vendor_name=bill.vendor_name,
        bill_date=bill.bill_date,
        due_date=bill.due_date,
        amount=bill.amount,
        tax_amount=bill.tax_amount,
        total_amount=bill.total_amount,
        amount_paid=bill.amount_paid,
        credited_amount=bill.credited_amount,
        balance_due=bill.balance_due,
        currency=bill.currency,
        status=cast(BillStatus, bill.status),
        is_overdue=is_overdue,
        aging_bucket=aging_bucket,
        posted_at=bill.posted_at,
        paid_at=bill.paid_at,
        notes=details.notes if details else "",
        attachment_ref=details.attachment_ref if details else "",
        tags=list(details.tags) if details else [],
        line_items=list(details.line_items) if details else [],
        created_at=bill.created_at,
    )


class VendorBillsService:
    """Manages standalone & PO-synced supplier bills, aging, partial payments, and offsets."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._mongo = VendorBillMongoRepository()
        self._audit = AuditService()

    async def create_bill(
        self,
        *,
        tenant_id: uuid.UUID,
        data: VendorBillCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> VendorBillRead:
        total = data.total_amount
        due = data.due_date or (data.bill_date + timedelta(days=30))
        async with self._pg.session() as session, session.begin():
            bill = VendorBill(
                tenant_id=tenant_id,
                bill_number=data.bill_number,
                vendor_invoice_ref=data.vendor_invoice_ref,
                source_type="standalone",
                reference_doc=None,
                vendor_id=data.vendor_id,
                vendor_code=data.vendor_code,
                vendor_name=data.vendor_name,
                bill_date=data.bill_date,
                due_date=due,
                amount=data.amount,
                tax_amount=data.tax_amount,
                total_amount=total,
                amount_paid=Decimal("0.00"),
                credited_amount=Decimal("0.00"),
                balance_due=total,
                currency=data.currency,
                status="draft",
                created_by=actor.user_id if actor else None,
            )
            await VendorBillRepository(session).add(bill)

        details = await self._mongo.upsert_details(
            tenant_id=tenant_id,
            bill_id=bill.id,
            notes=data.notes,
            attachment_ref=data.attachment_ref,
            tags=data.tags,
            line_items=data.line_items,
            metadata=data.metadata,
        )

        if record_audit:
            await self._audit.record(
                module="vendor_bills",
                action="bill.created",
                resource_type="vendor_bill",
                resource_id=bill.id,
                summary=f"Created vendor bill {bill.bill_number} ({bill.currency} {total:.2f})",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "bill_number": bill.bill_number,
                    "due_date": bill.due_date.isoformat(),
                    "total_amount": str(total),
                },
            )
        return _to_read(bill, details)

    async def post_bill(
        self,
        *,
        tenant_id: uuid.UUID,
        bill_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> VendorBillRead:
        """Post a standalone draft bill to AP and emit `vendor_bills.bill.posted`."""
        async with self._pg.session() as session, session.begin():
            bill = await VendorBillRepository(session).get_by_id(
                tenant_id, bill_id, for_update=True
            )
            if bill is None:
                raise LookupError(f"Vendor bill '{bill_id}' not found.")
            if bill.status != "draft":
                raise ValueError(f"Only draft bills can be posted (got '{bill.status}').")

            bill.status = "open"
            bill.posted_at = datetime.now(UTC)
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=VENDOR_BILL_POSTED,
                    aggregate_type="vendor_bill",
                    aggregate_id=bill.id,
                    tenant_id=tenant_id,
                    payload={
                        "bill_id": str(bill.id),
                        "tenant_id": str(tenant_id),
                        "bill_number": bill.bill_number,
                        "bill_date": bill.bill_date.isoformat(),
                        "due_date": bill.due_date.isoformat(),
                        "vendor_code": bill.vendor_code,
                        "vendor_name": bill.vendor_name,
                        "total_amount": str(bill.total_amount),
                        "currency": bill.currency,
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="vendor_bills",
                action="bill.posted",
                resource_type="vendor_bill",
                resource_id=bill.id,
                summary=(
                    f"Posted vendor bill {bill.bill_number} "
                    f"({bill.currency} {bill.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "open", "total_amount": str(bill.total_amount)},
            )

        details = await self._mongo.get_details_by_ids([bill.id])
        return _to_read(bill, details.get(bill.id))

    async def record_payment(
        self,
        *,
        tenant_id: uuid.UUID,
        bill_id: uuid.UUID,
        data: VendorBillPaymentInput,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> tuple[VendorBillRead, VendorBillPaymentRead]:
        """Apply a partial or full payment to an open bill and emit `vendor_bills.bill.paid`."""
        async with self._pg.session() as session, session.begin():
            bill = await VendorBillRepository(session).get_by_id(
                tenant_id, bill_id, for_update=True
            )
            if bill is None:
                raise LookupError(f"Vendor bill '{bill_id}' not found.")
            if bill.status not in ("open", "partially_paid"):
                raise ValueError(
                    f"Only open or partially_paid bills can be paid (got '{bill.status}')."
                )
            if data.amount > bill.balance_due:
                raise ValueError(
                    f"Payment ({data.amount}) exceeds balance due ({bill.balance_due})."
                )

            pay_repo = VendorBillPaymentRepository(session)
            seq = await pay_repo.count_for_bill(bill.id) + 1
            payment_number = f"{bill.bill_number}-P{seq:02d}"
            payment = VendorBillPayment(
                tenant_id=tenant_id,
                bill_id=bill.id,
                payment_number=payment_number,
                amount=data.amount,
                payment_method=data.payment_method,
                payment_date=data.payment_date,
                reference=data.reference,
                created_by=actor.user_id if actor else None,
            )
            await pay_repo.add(payment)

            bill.amount_paid = (bill.amount_paid + data.amount).quantize(Decimal("0.01"))
            bill.balance_due = max(
                Decimal("0.00"),
                (bill.total_amount - bill.amount_paid - bill.credited_amount).quantize(
                    Decimal("0.01")
                ),
            )
            if bill.balance_due == 0:
                bill.status = "paid"
                bill.paid_at = datetime.now(UTC)
            else:
                bill.status = "partially_paid"
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=VENDOR_BILL_PAID,
                    aggregate_type="vendor_bill_payment",
                    aggregate_id=payment.id,
                    tenant_id=tenant_id,
                    payload={
                        "bill_id": str(bill.id),
                        "tenant_id": str(tenant_id),
                        "bill_number": bill.bill_number,
                        "payment_number": payment_number,
                        "payment_date": data.payment_date.isoformat(),
                        "payment_method": data.payment_method,
                        "vendor_code": bill.vendor_code,
                        "vendor_name": bill.vendor_name,
                        "amount": str(data.amount),
                        "currency": bill.currency,
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="vendor_bills",
                action="bill.payment_recorded",
                resource_type="vendor_bill",
                resource_id=bill.id,
                summary=(
                    f"Paid {bill.currency} {data.amount:.2f} on {bill.bill_number} "
                    f"(balance: {bill.balance_due:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "payment_number": payment_number,
                    "status": bill.status,
                    "balance_due": str(bill.balance_due),
                },
            )

        details = await self._mongo.get_details_by_ids([bill.id])
        return (
            _to_read(bill, details.get(bill.id)),
            VendorBillPaymentRead(
                id=payment.id,
                bill_id=bill.id,
                bill_number=bill.bill_number,
                payment_number=payment.payment_number,
                amount=payment.amount,
                payment_method=cast(BillPaymentMethod, payment.payment_method),
                payment_date=payment.payment_date,
                reference=payment.reference,
                occurred_at=payment.occurred_at,
            ),
        )

    async def sync_purchase_order_billed(self, event: DomainEvent) -> None:
        """Mirror a billed PO as an open bill in the AP ledger (no duplicate AP journal)."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        po_number = str(p["po_number"]).strip().upper()
        bill_number = f"POBILL-{po_number}"
        bill_date = (
            date.fromisoformat(str(p["order_date"])) if p.get("order_date") else date.today()
        )
        total = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))

        async with self._pg.session() as session, session.begin():
            repo = VendorBillRepository(session)
            if await repo.get_by_number(tenant_id, bill_number) is not None:
                return
            await repo.add(
                VendorBill(
                    tenant_id=tenant_id,
                    bill_number=bill_number,
                    vendor_invoice_ref=po_number,
                    source_type="purchase_order",
                    reference_doc=po_number,
                    vendor_id=uuid.UUID(str(p["vendor_id"])) if p.get("vendor_id") else None,
                    vendor_code=str(p.get("vendor_code", "")),
                    vendor_name=str(p.get("vendor_name", "")),
                    bill_date=bill_date,
                    due_date=bill_date + timedelta(days=30),
                    amount=total,
                    tax_amount=Decimal("0.00"),
                    total_amount=total,
                    amount_paid=Decimal("0.00"),
                    credited_amount=Decimal("0.00"),
                    balance_due=total,
                    currency=str(p.get("currency", "USD")),
                    status="open",
                    posted_at=datetime.now(UTC),
                )
            )

    async def sync_purchase_order_paid(self, event: DomainEvent) -> None:
        """Mark the mirrored PO-backed bill paid when `purchasing.order.paid` fires."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        po_number = str(p["po_number"]).strip().upper()
        async with self._pg.session() as session, session.begin():
            bill = await VendorBillRepository(session).get_by_reference(
                tenant_id, po_number, for_update=True
            )
            if bill is None or bill.status == "paid":
                return
            bill.amount_paid = (bill.total_amount - bill.credited_amount).quantize(Decimal("0.01"))
            bill.balance_due = Decimal("0.00")
            bill.status = "paid"
            bill.paid_at = datetime.now(UTC)

    async def sync_vendor_credit_issued(self, event: DomainEvent) -> None:
        """Idempotently offset a vendor credit bill against its referenced vendor bill."""
        p = event.payload
        if str(p.get("bill_type")) != "vendor_credit":
            return
        ref = str(p.get("reference_doc") or "").strip().upper()
        if not ref:
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        credit_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))

        async with self._pg.session() as session:
            repo = VendorBillRepository(session)
            bill = await repo.get_by_number(tenant_id, ref)
            if bill is None:
                bill = await repo.get_by_reference(tenant_id, ref)
            if bill is None:
                return
            bill_id = bill.id

        applied = await self._mongo.mark_credit_applied(
            tenant_id=tenant_id,
            bill_id=bill_id,
            event_id=str(event.event_id),
        )
        if not applied:
            return

        async with self._pg.session() as session, session.begin():
            locked = await VendorBillRepository(session).get_by_id(
                tenant_id, bill_id, for_update=True
            )
            if locked is None:
                return
            locked.credited_amount = (locked.credited_amount + credit_amount).quantize(
                Decimal("0.01")
            )
            locked.balance_due = max(
                Decimal("0.00"),
                (locked.total_amount - locked.amount_paid - locked.credited_amount).quantize(
                    Decimal("0.01")
                ),
            )
            if locked.balance_due == 0 and locked.status in ("open", "partially_paid"):
                locked.status = "paid"
                locked.paid_at = datetime.now(UTC)

    async def sync_vendor_projection(self, event: DomainEvent) -> None:
        p = event.payload
        if str(p.get("partner_type", "customer")) == "customer":
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._mongo.upsert_vendor_projection(
            partner_id=uuid.UUID(str(p["partner_id"])),
            tenant_id=tenant_id,
            code=str(p["code"]),
            name=str(p["name"]),
            partner_type=str(p.get("partner_type", "vendor")),
            source_event_id=event.event_id,
        )

    async def list_bills(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[VendorBillRead]:
        async with self._pg.session() as session:
            bills = await VendorBillRepository(session).list_for_tenant(tenant_id, limit=limit)
        details = await self._mongo.get_details_by_ids([b.id for b in bills])
        return [_to_read(b, details.get(b.id)) for b in bills]

    async def list_payments(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[VendorBillPaymentRead]:
        async with self._pg.session() as session:
            rows = await VendorBillPaymentRepository(session).list_for_tenant(
                tenant_id, limit=limit
            )
        return [
            VendorBillPaymentRead(
                id=p.id,
                bill_id=p.bill_id,
                bill_number=p.bill.bill_number,
                payment_number=p.payment_number,
                amount=p.amount,
                payment_method=cast(BillPaymentMethod, p.payment_method),
                payment_date=p.payment_date,
                reference=p.reference,
                occurred_at=p.occurred_at,
            )
            for p in rows
        ]

    async def list_vendors(self, tenant_id: uuid.UUID) -> list[VendorBillVendorOption]:
        docs = await self._mongo.list_vendors(tenant_id)
        return [
            VendorBillVendorOption(
                partner_id=d.partner_id,
                code=d.code,
                name=d.name,
                partner_type=d.partner_type,
                synced_at=d.synced_at,
            )
            for d in docs
        ]
