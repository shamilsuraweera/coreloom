"""Domain services for sales orders, invoicing, and event-driven master_data projections."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.sales.models_pg import SalesOrder, SalesOrderLine
from modules.sales.repositories import SalesOrderRepository, SalesProjectionRepository
from modules.sales.schemas import (
    ItemType,
    OrderCreate,
    OrderLineRead,
    OrderRead,
    OrderStatus,
    SalesCustomerOption,
    SalesItemOption,
)

ORDER_INVOICED = "sales.order.invoiced"
ORDER_PAID = "sales.order.paid"


def _to_order_read(
    order: SalesOrder,
    *,
    notes: str = "",
    metadata: dict[str, object] | None = None,
) -> OrderRead:
    return OrderRead(
        id=order.id,
        tenant_id=order.tenant_id,
        order_number=order.order_number,
        customer_id=order.customer_id,
        customer_code=order.customer_code,
        customer_name=order.customer_name,
        order_date=order.order_date,
        currency=order.currency,
        status=cast(OrderStatus, order.status),
        total_amount=order.total_amount,
        invoiced_at=order.invoiced_at,
        paid_at=order.paid_at,
        notes=notes,
        metadata=dict(metadata or {}),
        lines=[
            OrderLineRead(
                id=line.id,
                item_id=line.item_id,
                sku=line.sku,
                item_name=line.item_name,
                item_type=cast(ItemType, line.item_type),
                quantity=line.quantity,
                unit_price=line.unit_price,
                line_total=line.line_total,
            )
            for line in order.lines
        ],
        created_at=order.created_at,
    )


class SalesService:
    """Manages sales orders, invoicing outbox events, and Mongo read projections."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._projections = SalesProjectionRepository()
        self._audit = AuditService()

    async def create_order(
        self,
        *,
        tenant_id: uuid.UUID,
        data: OrderCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> OrderRead:
        """Create a draft sales order in PostgreSQL and flexible details in MongoDB."""
        total_amount = sum((line.line_total for line in data.lines), Decimal("0.00"))
        async with self._pg.session() as session, session.begin():
            order = SalesOrder(
                tenant_id=tenant_id,
                order_number=data.order_number,
                customer_id=data.customer_id,
                customer_code=data.customer_code,
                customer_name=data.customer_name,
                order_date=data.order_date,
                currency=data.currency,
                status="draft",
                total_amount=total_amount,
                created_by=actor.user_id if actor else None,
            )
            for line in data.lines:
                order.lines.append(
                    SalesOrderLine(
                        item_id=line.item_id,
                        sku=line.sku,
                        item_name=line.item_name,
                        item_type=line.item_type,
                        quantity=line.quantity,
                        unit_price=line.unit_price,
                        line_total=line.line_total,
                    )
                )
            await SalesOrderRepository(session).add(order)

        details = await self._projections.upsert_order_details(
            order_id=order.id,
            tenant_id=tenant_id,
            notes=data.notes,
            metadata=data.metadata,
        )

        if record_audit:
            await self._audit.record(
                module="sales",
                action="order.created",
                resource_type="sales_order",
                resource_id=order.id,
                summary=(
                    f"Created sales order {order.order_number} "
                    f"({order.currency} {total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "order_number": order.order_number,
                    "customer_code": order.customer_code,
                    "total_amount": str(total_amount),
                    "status": order.status,
                },
            )

        return _to_order_read(order, notes=details.notes, metadata=details.metadata)

    async def invoice_order(
        self,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> OrderRead:
        """Atomically invoice a draft order and emit `sales.order.invoiced` via the outbox."""
        async with self._pg.session() as session, session.begin():
            repo = SalesOrderRepository(session)
            order = await repo.get_by_id(tenant_id, order_id)
            if order is None:
                raise LookupError(f"Sales order '{order_id}' not found.")
            if order.status == "invoiced":
                raise ValueError(f"Sales order '{order.order_number}' is already invoiced.")
            if order.status == "cancelled":
                raise ValueError(f"Cancelled order '{order.order_number}' cannot be invoiced.")

            product_total = sum(
                (line.line_total for line in order.lines if line.item_type == "product"),
                Decimal("0.00"),
            )
            service_total = sum(
                (line.line_total for line in order.lines if line.item_type == "service"),
                Decimal("0.00"),
            )

            now = datetime.now(UTC)
            order.status = "invoiced"
            order.invoiced_at = now
            await session.flush()

            event = DomainEvent(
                event_type=ORDER_INVOICED,
                aggregate_type="sales_order",
                aggregate_id=order.id,
                tenant_id=tenant_id,
                payload={
                    "order_id": str(order.id),
                    "tenant_id": str(tenant_id),
                    "order_number": order.order_number,
                    "order_date": order.order_date.isoformat(),
                    "customer_id": str(order.customer_id),
                    "customer_code": order.customer_code,
                    "customer_name": order.customer_name,
                    "currency": order.currency,
                    "total_amount": str(order.total_amount),
                    "product_total": str(product_total),
                    "service_total": str(service_total),
                    "lines": [
                        {
                            "item_id": str(line.item_id),
                            "sku": line.sku,
                            "item_name": line.item_name,
                            "item_type": line.item_type,
                            "quantity": str(line.quantity),
                        }
                        for line in order.lines
                    ],
                },
            )
            await enqueue_event(session, event, notify=notify)

        if record_audit:
            await self._audit.record(
                module="sales",
                action="order.invoiced",
                resource_type="sales_order",
                resource_id=order.id,
                summary=(
                    f"Invoiced order {order.order_number} "
                    f"({order.currency} {order.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "order_number": order.order_number,
                    "status": "invoiced",
                    "total_amount": str(order.total_amount),
                    "product_total": str(product_total),
                    "service_total": str(service_total),
                },
            )

        details_map = await self._projections.get_details_by_order_ids([order.id])
        details = details_map.get(order.id)
        return _to_order_read(
            order,
            notes=details.notes if details else "",
            metadata=details.metadata if details else {},
        )

    async def mark_order_paid(
        self,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> OrderRead:
        """Atomically record customer payment and emit `sales.order.paid` (DR Cash / CR AR)."""
        async with self._pg.session() as session, session.begin():
            order = await SalesOrderRepository(session).get_by_id(tenant_id, order_id)
            if order is None:
                raise LookupError(f"Sales order '{order_id}' not found.")
            if order.status != "invoiced":
                raise ValueError(f"Only invoiced orders can be marked paid (got '{order.status}').")
            now = datetime.now(UTC)
            order.status = "paid"
            order.paid_at = now
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=ORDER_PAID,
                    aggregate_type="sales_order",
                    aggregate_id=order.id,
                    tenant_id=tenant_id,
                    payload={
                        "order_id": str(order.id),
                        "tenant_id": str(tenant_id),
                        "order_number": order.order_number,
                        "paid_date": now.date().isoformat(),
                        "customer_code": order.customer_code,
                        "customer_name": order.customer_name,
                        "currency": order.currency,
                        "total_amount": str(order.total_amount),
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="sales",
                action="order.paid",
                resource_type="sales_order",
                resource_id=order.id,
                summary=(
                    f"Received payment for {order.order_number} "
                    f"({order.currency} {order.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "paid", "total_amount": str(order.total_amount)},
            )

        details_map = await self._projections.get_details_by_order_ids([order.id])
        details = details_map.get(order.id)
        return _to_order_read(
            order,
            notes=details.notes if details else "",
            metadata=details.metadata if details else {},
        )

    async def list_orders(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[OrderRead]:
        async with self._pg.session() as session:
            orders = await SalesOrderRepository(session).list_for_tenant(tenant_id, limit=limit)
        details_map = await self._projections.get_details_by_order_ids([o.id for o in orders])
        return [
            _to_order_read(
                o,
                notes=details_map[o.id].notes if o.id in details_map else "",
                metadata=details_map[o.id].metadata if o.id in details_map else {},
            )
            for o in orders
        ]

    async def sync_item_projection(self, event: DomainEvent) -> None:
        """Idempotently project `master_data.item.created` into MongoDB for order selection."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._projections.upsert_item_projection(
            item_id=uuid.UUID(str(p["item_id"])),
            tenant_id=tenant_id,
            sku=str(p["sku"]),
            name=str(p["name"]),
            item_type=str(p.get("item_type", "product")),
            base_price=str(p.get("base_price", "0.00")),
            currency=str(p.get("currency", "USD")),
            source_event_id=event.event_id,
        )

    async def sync_customer_projection(self, event: DomainEvent) -> None:
        """Project `master_data.partner.created` for customer/both partners into MongoDB."""
        p = event.payload
        partner_type = str(p.get("partner_type", "customer"))
        if partner_type == "vendor":
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._projections.upsert_customer_projection(
            partner_id=uuid.UUID(str(p["partner_id"])),
            tenant_id=tenant_id,
            code=str(p["code"]),
            name=str(p["name"]),
            partner_type=partner_type,
            source_event_id=event.event_id,
        )

    async def sync_won_deal(self, event: DomainEvent) -> None:
        """Record a won CRM deal inside sales' MongoDB queue for order conversion."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._projections.upsert_won_deal(
            lead_id=uuid.UUID(str(p["lead_id"])),
            tenant_id=tenant_id,
            lead_number=str(p["lead_number"]),
            company_name=str(p["company_name"]),
            contact_name=str(p.get("contact_name", "")),
            expected_value=str(p.get("expected_value", "0.00")),
            currency=str(p.get("currency", "USD")),
            partner_code=str(p["partner_code"]) if p.get("partner_code") else None,
            source_event_id=event.event_id,
        )

    async def list_won_deals(self, tenant_id: uuid.UUID) -> list[dict[str, object]]:
        docs = await self._projections.list_won_deals(tenant_id)
        return [
            {
                "id": str(d.lead_id),
                "lead_number": d.lead_number,
                "company_name": d.company_name,
                "contact_name": d.contact_name,
                "expected_value": d.expected_value,
                "currency": d.currency,
                "partner_code": d.partner_code or "-",
                "synced_at": d.synced_at.isoformat(timespec="seconds"),
            }
            for d in docs
        ]

    async def list_item_options(self, tenant_id: uuid.UUID) -> list[SalesItemOption]:
        docs = await self._projections.list_items(tenant_id)
        return [
            SalesItemOption(
                item_id=d.item_id,
                sku=d.sku,
                name=d.name,
                item_type=d.item_type,
                base_price=d.base_price,
                currency=d.currency,
                synced_at=d.synced_at,
            )
            for d in docs
        ]

    async def list_customer_options(self, tenant_id: uuid.UUID) -> list[SalesCustomerOption]:
        docs = await self._projections.list_customers(tenant_id)
        return [
            SalesCustomerOption(
                partner_id=d.partner_id,
                code=d.code,
                name=d.name,
                partner_type=d.partner_type,
                synced_at=d.synced_at,
            )
            for d in docs
        ]
