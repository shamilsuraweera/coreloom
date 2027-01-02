"""Domain services for unified customer invoices (standalone + SO sync + credit offsets)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.customer_invoices.models_mongo import CustomerInvoiceDetailsDocument
from modules.customer_invoices.models_pg import CustomerInvoice, CustomerInvoicePayment
from modules.customer_invoices.repositories import (
    CustomerInvoiceMongoRepository,
    CustomerInvoicePaymentRepository,
    CustomerInvoiceRepository,
)
from modules.customer_invoices.schemas import (
    CustomerInvoiceCreate,
    CustomerInvoiceCustomerOption,
    CustomerInvoicePaymentInput,
    CustomerInvoicePaymentRead,
    CustomerInvoiceRead,
    InvoicePaymentMethod,
    InvoiceSourceType,
    InvoiceStatus,
)

CUSTOMER_INVOICE_POSTED = "customer_invoices.invoice.posted"
CUSTOMER_INVOICE_PAID = "customer_invoices.invoice.paid"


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


def _to_read(
    invoice: CustomerInvoice, details: CustomerInvoiceDetailsDocument | None
) -> CustomerInvoiceRead:
    is_overdue, aging_bucket = _compute_aging(invoice.status, invoice.due_date)
    return CustomerInvoiceRead(
        id=invoice.id,
        tenant_id=invoice.tenant_id,
        invoice_number=invoice.invoice_number,
        source_type=cast(InvoiceSourceType, invoice.source_type),
        reference_doc=invoice.reference_doc,
        customer_id=invoice.customer_id,
        customer_code=invoice.customer_code,
        customer_name=invoice.customer_name,
        revenue_account_code=invoice.revenue_account_code,
        invoice_date=invoice.invoice_date,
        due_date=invoice.due_date,
        amount=invoice.amount,
        tax_amount=invoice.tax_amount,
        total_amount=invoice.total_amount,
        amount_paid=invoice.amount_paid,
        credited_amount=invoice.credited_amount,
        balance_due=invoice.balance_due,
        currency=invoice.currency,
        status=cast(InvoiceStatus, invoice.status),
        is_overdue=is_overdue,
        aging_bucket=aging_bucket,
        posted_at=invoice.posted_at,
        paid_at=invoice.paid_at,
        notes=details.notes if details else "",
        attachment_ref=details.attachment_ref if details else "",
        tags=list(details.tags) if details else [],
        line_items=list(details.line_items) if details else [],
        created_at=invoice.created_at,
    )


class CustomerInvoicesService:
    """Manages standalone & SO-synced AR invoices, aging, partial payments, and credit offsets."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._mongo = CustomerInvoiceMongoRepository()
        self._audit = AuditService()

    async def create_invoice(
        self,
        *,
        tenant_id: uuid.UUID,
        data: CustomerInvoiceCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> CustomerInvoiceRead:
        total = data.total_amount
        due = data.due_date or (data.invoice_date + timedelta(days=30))
        async with self._pg.session() as session, session.begin():
            invoice = CustomerInvoice(
                tenant_id=tenant_id,
                invoice_number=data.invoice_number,
                source_type="standalone",
                reference_doc=None,
                customer_id=data.customer_id,
                customer_code=data.customer_code,
                customer_name=data.customer_name,
                revenue_account_code=data.revenue_account_code,
                invoice_date=data.invoice_date,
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
            await CustomerInvoiceRepository(session).add(invoice)

        details = await self._mongo.upsert_details(
            tenant_id=tenant_id,
            invoice_id=invoice.id,
            notes=data.notes,
            attachment_ref=data.attachment_ref,
            tags=data.tags,
            line_items=data.line_items,
            metadata=data.metadata,
        )

        if record_audit:
            await self._audit.record(
                module="customer_invoices",
                action="invoice.created",
                resource_type="customer_invoice",
                resource_id=invoice.id,
                summary=(
                    f"Created invoice {invoice.invoice_number} ({invoice.currency} {total:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "invoice_number": invoice.invoice_number,
                    "due_date": invoice.due_date.isoformat(),
                    "total_amount": str(total),
                },
            )
        return _to_read(invoice, details)

    async def post_invoice(
        self,
        *,
        tenant_id: uuid.UUID,
        invoice_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> CustomerInvoiceRead:
        """Post a standalone draft invoice to AR and emit `customer_invoices.invoice.posted`."""
        async with self._pg.session() as session, session.begin():
            invoice = await CustomerInvoiceRepository(session).get_by_id(
                tenant_id, invoice_id, for_update=True
            )
            if invoice is None:
                raise LookupError(f"Customer invoice '{invoice_id}' not found.")
            if invoice.status != "draft":
                raise ValueError(f"Only draft invoices can be posted (got '{invoice.status}').")

            invoice.status = "open"
            invoice.posted_at = datetime.now(UTC)
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=CUSTOMER_INVOICE_POSTED,
                    aggregate_type="customer_invoice",
                    aggregate_id=invoice.id,
                    tenant_id=tenant_id,
                    payload={
                        "invoice_id": str(invoice.id),
                        "tenant_id": str(tenant_id),
                        "invoice_number": invoice.invoice_number,
                        "invoice_date": invoice.invoice_date.isoformat(),
                        "due_date": invoice.due_date.isoformat(),
                        "customer_code": invoice.customer_code,
                        "customer_name": invoice.customer_name,
                        "revenue_account_code": invoice.revenue_account_code,
                        "total_amount": str(invoice.total_amount),
                        "currency": invoice.currency,
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="customer_invoices",
                action="invoice.posted",
                resource_type="customer_invoice",
                resource_id=invoice.id,
                summary=(
                    f"Posted invoice {invoice.invoice_number} "
                    f"({invoice.currency} {invoice.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "open", "total_amount": str(invoice.total_amount)},
            )

        details = await self._mongo.get_details_by_ids([invoice.id])
        return _to_read(invoice, details.get(invoice.id))

    async def record_payment(
        self,
        *,
        tenant_id: uuid.UUID,
        invoice_id: uuid.UUID,
        data: CustomerInvoicePaymentInput,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> tuple[CustomerInvoiceRead, CustomerInvoicePaymentRead]:
        """Record partial/full receipt and emit `customer_invoices.invoice.paid`."""
        async with self._pg.session() as session, session.begin():
            invoice = await CustomerInvoiceRepository(session).get_by_id(
                tenant_id, invoice_id, for_update=True
            )
            if invoice is None:
                raise LookupError(f"Customer invoice '{invoice_id}' not found.")
            if invoice.status not in ("open", "partially_paid"):
                raise ValueError(
                    f"Only open or partially_paid invoices can be paid (got '{invoice.status}')."
                )
            if data.amount > invoice.balance_due:
                raise ValueError(
                    f"Payment ({data.amount}) exceeds balance due ({invoice.balance_due})."
                )

            pay_repo = CustomerInvoicePaymentRepository(session)
            seq = await pay_repo.count_for_invoice(invoice.id) + 1
            payment_number = f"{invoice.invoice_number}-R{seq:02d}"
            payment = CustomerInvoicePayment(
                tenant_id=tenant_id,
                invoice_id=invoice.id,
                payment_number=payment_number,
                amount=data.amount,
                payment_method=data.payment_method,
                payment_date=data.payment_date,
                reference=data.reference,
                created_by=actor.user_id if actor else None,
            )
            await pay_repo.add(payment)

            invoice.amount_paid = (invoice.amount_paid + data.amount).quantize(Decimal("0.01"))
            invoice.balance_due = max(
                Decimal("0.00"),
                (invoice.total_amount - invoice.amount_paid - invoice.credited_amount).quantize(
                    Decimal("0.01")
                ),
            )
            if invoice.balance_due == 0:
                invoice.status = "paid"
                invoice.paid_at = datetime.now(UTC)
            else:
                invoice.status = "partially_paid"
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=CUSTOMER_INVOICE_PAID,
                    aggregate_type="customer_invoice_payment",
                    aggregate_id=payment.id,
                    tenant_id=tenant_id,
                    payload={
                        "invoice_id": str(invoice.id),
                        "tenant_id": str(tenant_id),
                        "invoice_number": invoice.invoice_number,
                        "payment_number": payment_number,
                        "payment_date": data.payment_date.isoformat(),
                        "payment_method": data.payment_method,
                        "customer_code": invoice.customer_code,
                        "customer_name": invoice.customer_name,
                        "amount": str(data.amount),
                        "currency": invoice.currency,
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="customer_invoices",
                action="invoice.payment_recorded",
                resource_type="customer_invoice",
                resource_id=invoice.id,
                summary=(
                    f"Received {invoice.currency} {data.amount:.2f} on {invoice.invoice_number} "
                    f"(balance: {invoice.balance_due:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "payment_number": payment_number,
                    "status": invoice.status,
                    "balance_due": str(invoice.balance_due),
                },
            )

        details = await self._mongo.get_details_by_ids([invoice.id])
        return (
            _to_read(invoice, details.get(invoice.id)),
            CustomerInvoicePaymentRead(
                id=payment.id,
                invoice_id=invoice.id,
                invoice_number=invoice.invoice_number,
                payment_number=payment.payment_number,
                amount=payment.amount,
                payment_method=cast(InvoicePaymentMethod, payment.payment_method),
                payment_date=payment.payment_date,
                reference=payment.reference,
                occurred_at=payment.occurred_at,
            ),
        )

    async def sync_sales_order_invoiced(self, event: DomainEvent) -> None:
        """Mirror an invoiced SO as an open invoice in AR ledger (no duplicate AR journal)."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        order_number = str(p["order_number"]).strip().upper()
        invoice_number = f"SOINV-{order_number}"
        inv_date = date.fromisoformat(str(p["order_date"])) if p.get("order_date") else date.today()
        total = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))

        async with self._pg.session() as session, session.begin():
            repo = CustomerInvoiceRepository(session)
            if await repo.get_by_number(tenant_id, invoice_number) is not None:
                return
            await repo.add(
                CustomerInvoice(
                    tenant_id=tenant_id,
                    invoice_number=invoice_number,
                    source_type="sales_order",
                    reference_doc=order_number,
                    customer_id=uuid.UUID(str(p["customer_id"])) if p.get("customer_id") else None,
                    customer_code=str(p.get("customer_code", "")),
                    customer_name=str(p.get("customer_name", "")),
                    revenue_account_code="4000",
                    invoice_date=inv_date,
                    due_date=inv_date + timedelta(days=30),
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

    async def sync_sales_order_paid(self, event: DomainEvent) -> None:
        """Mark the mirrored SO-backed invoice paid when `sales.order.paid` fires."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        order_number = str(p["order_number"]).strip().upper()
        async with self._pg.session() as session, session.begin():
            invoice = await CustomerInvoiceRepository(session).get_by_reference(
                tenant_id, order_number, for_update=True
            )
            if invoice is None or invoice.status == "paid":
                return
            invoice.amount_paid = (invoice.total_amount - invoice.credited_amount).quantize(
                Decimal("0.01")
            )
            invoice.balance_due = Decimal("0.00")
            invoice.status = "paid"
            invoice.paid_at = datetime.now(UTC)

    async def sync_customer_credit_issued(self, event: DomainEvent) -> None:
        """Idempotently offset a customer credit note against its referenced invoice."""
        p = event.payload
        if str(p.get("bill_type")) != "customer_credit":
            return
        ref = str(p.get("reference_doc") or "").strip().upper()
        if not ref:
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        credit_amount = Decimal(str(p["total_amount"])).quantize(Decimal("0.01"))

        async with self._pg.session() as session:
            repo = CustomerInvoiceRepository(session)
            invoice = await repo.get_by_number(tenant_id, ref)
            if invoice is None:
                invoice = await repo.get_by_reference(tenant_id, ref)
            if invoice is None:
                return
            invoice_id = invoice.id

        applied = await self._mongo.mark_credit_applied(
            tenant_id=tenant_id,
            invoice_id=invoice_id,
            event_id=str(event.event_id),
        )
        if not applied:
            return

        async with self._pg.session() as session, session.begin():
            locked = await CustomerInvoiceRepository(session).get_by_id(
                tenant_id, invoice_id, for_update=True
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

    async def sync_customer_projection(self, event: DomainEvent) -> None:
        p = event.payload
        if str(p.get("partner_type", "customer")) == "vendor":
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._mongo.upsert_customer_projection(
            partner_id=uuid.UUID(str(p["partner_id"])),
            tenant_id=tenant_id,
            code=str(p["code"]),
            name=str(p["name"]),
            partner_type=str(p.get("partner_type", "customer")),
            source_event_id=event.event_id,
        )

    async def list_invoices(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[CustomerInvoiceRead]:
        async with self._pg.session() as session:
            invoices = await CustomerInvoiceRepository(session).list_for_tenant(
                tenant_id, limit=limit
            )
        details = await self._mongo.get_details_by_ids([i.id for i in invoices])
        return [_to_read(i, details.get(i.id)) for i in invoices]

    async def list_payments(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[CustomerInvoicePaymentRead]:
        async with self._pg.session() as session:
            rows = await CustomerInvoicePaymentRepository(session).list_for_tenant(
                tenant_id, limit=limit
            )
        return [
            CustomerInvoicePaymentRead(
                id=p.id,
                invoice_id=p.invoice_id,
                invoice_number=p.invoice.invoice_number,
                payment_number=p.payment_number,
                amount=p.amount,
                payment_method=cast(InvoicePaymentMethod, p.payment_method),
                payment_date=p.payment_date,
                reference=p.reference,
                occurred_at=p.occurred_at,
            )
            for p in rows
        ]

    async def list_customers(self, tenant_id: uuid.UUID) -> list[CustomerInvoiceCustomerOption]:
        docs = await self._mongo.list_customers(tenant_id)
        return [
            CustomerInvoiceCustomerOption(
                partner_id=d.partner_id,
                code=d.code,
                name=d.name,
                partner_type=d.partner_type,
                synced_at=d.synced_at,
            )
            for d in docs
        ]
