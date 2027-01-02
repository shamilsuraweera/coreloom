"""Domain services for purchase orders, goods receipt, billing, and projections."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.purchasing.models_pg import PurchaseOrder, PurchaseOrderLine
from modules.purchasing.repositories import (
    PurchaseOrderRepository,
    PurchasingMongoRepository,
)
from modules.purchasing.schemas import (
    ItemType,
    PurchaseItemOption,
    PurchaseOrderCreate,
    PurchaseOrderLineRead,
    PurchaseOrderRead,
    PurchaseOrderStatus,
    PurchaseVendorOption,
)

PO_RECEIVED = "purchasing.order.received"
PO_BILLED = "purchasing.order.billed"
PO_PAID = "purchasing.order.paid"


def _to_po_read(
    order: PurchaseOrder,
    *,
    notes: str = "",
    metadata: dict[str, object] | None = None,
) -> PurchaseOrderRead:
    return PurchaseOrderRead(
        id=order.id,
        tenant_id=order.tenant_id,
        po_number=order.po_number,
        vendor_id=order.vendor_id,
        vendor_code=order.vendor_code,
        vendor_name=order.vendor_name,
        order_date=order.order_date,
        currency=order.currency,
        status=cast(PurchaseOrderStatus, order.status),
        total_amount=order.total_amount,
        received_at=order.received_at,
        billed_at=order.billed_at,
        paid_at=order.paid_at,
        notes=notes,
        metadata=dict(metadata or {}),
        lines=[
            PurchaseOrderLineRead(
                id=line.id,
                item_id=line.item_id,
                sku=line.sku,
                item_name=line.item_name,
                item_type=cast(ItemType, line.item_type),
                quantity=line.quantity,
                unit_cost=line.unit_cost,
                line_total=line.line_total,
            )
            for line in order.lines
        ],
        created_at=order.created_at,
    )


class PurchasingService:
    """Coordinates PostgreSQL POs, outbox events, Mongo order details, and projections."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._mongo = PurchasingMongoRepository()
        self._audit = AuditService()

    async def create_order(
        self,
        *,
        tenant_id: uuid.UUID,
        data: PurchaseOrderCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> PurchaseOrderRead:
        total_amount = sum((line.line_total for line in data.lines), Decimal("0.00"))
        async with self._pg.session() as session, session.begin():
            order = PurchaseOrder(
                tenant_id=tenant_id,
                po_number=data.po_number,
                vendor_id=data.vendor_id,
                vendor_code=data.vendor_code,
                vendor_name=data.vendor_name,
                order_date=data.order_date,
                currency=data.currency,
                status="draft",
                total_amount=total_amount,
                created_by=actor.user_id if actor else None,
            )
            for line in data.lines:
                order.lines.append(
                    PurchaseOrderLine(
                        item_id=line.item_id,
                        sku=line.sku,
                        item_name=line.item_name,
                        item_type=line.item_type,
                        quantity=line.quantity,
                        unit_cost=line.unit_cost,
                        line_total=line.line_total,
                    )
                )
            await PurchaseOrderRepository(session).add(order)

        details = await self._mongo.upsert_order_details(
            order_id=order.id,
            tenant_id=tenant_id,
            notes=data.notes,
            metadata=data.metadata,
        )

        if record_audit:
            await self._audit.record(
                module="purchasing",
                action="order.created",
                resource_type="purchase_order",
                resource_id=order.id,
                summary=f"Created PO {order.po_number} ({order.currency} {total_amount:.2f})",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "po_number": order.po_number,
                    "vendor_code": order.vendor_code,
                    "total_amount": str(total_amount),
                    "status": order.status,
                },
            )

        return _to_po_read(order, notes=details.notes, metadata=details.metadata)

    async def receive_order(
        self,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> PurchaseOrderRead:
        """Atomically mark PO received and emit `purchasing.order.received` (adds stock)."""
        async with self._pg.session() as session, session.begin():
            order = await PurchaseOrderRepository(session).get_by_id(
                tenant_id, order_id, for_update=True
            )
            if order is None:
                raise LookupError(f"Purchase order '{order_id}' not found.")
            if order.status != "draft":
                raise ValueError(f"Only draft POs can be received (got '{order.status}').")

            order.status = "received"
            order.received_at = datetime.now(UTC)
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=PO_RECEIVED,
                    aggregate_type="purchase_order",
                    aggregate_id=order.id,
                    tenant_id=tenant_id,
                    payload={
                        "order_id": str(order.id),
                        "tenant_id": str(tenant_id),
                        "po_number": order.po_number,
                        "vendor_code": order.vendor_code,
                        "vendor_name": order.vendor_name,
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
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="purchasing",
                action="order.received",
                resource_type="purchase_order",
                resource_id=order.id,
                summary=f"Received goods for PO {order.po_number}",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"po_number": order.po_number, "status": "received"},
            )

        details_map = await self._mongo.get_details_by_order_ids([order.id])
        details = details_map.get(order.id)
        return _to_po_read(
            order,
            notes=details.notes if details else "",
            metadata=details.metadata if details else {},
        )

    async def bill_order(
        self,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> PurchaseOrderRead:
        """Atomically mark PO billed and emit `purchasing.order.billed` (posts AP journal)."""
        async with self._pg.session() as session, session.begin():
            order = await PurchaseOrderRepository(session).get_by_id(
                tenant_id, order_id, for_update=True
            )
            if order is None:
                raise LookupError(f"Purchase order '{order_id}' not found.")
            if order.status != "received":
                raise ValueError(f"Only received POs can be billed (got '{order.status}').")

            order.status = "billed"
            order.billed_at = datetime.now(UTC)
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=PO_BILLED,
                    aggregate_type="purchase_order",
                    aggregate_id=order.id,
                    tenant_id=tenant_id,
                    payload={
                        "order_id": str(order.id),
                        "tenant_id": str(tenant_id),
                        "po_number": order.po_number,
                        "order_date": order.order_date.isoformat(),
                        "vendor_id": str(order.vendor_id),
                        "vendor_code": order.vendor_code,
                        "vendor_name": order.vendor_name,
                        "currency": order.currency,
                        "total_amount": str(order.total_amount),
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="purchasing",
                action="order.billed",
                resource_type="purchase_order",
                resource_id=order.id,
                summary=f"Billed PO {order.po_number} ({order.currency} {order.total_amount:.2f})",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "po_number": order.po_number,
                    "status": "billed",
                    "total_amount": str(order.total_amount),
                },
            )

        details_map = await self._mongo.get_details_by_order_ids([order.id])
        details = details_map.get(order.id)
        return _to_po_read(
            order,
            notes=details.notes if details else "",
            metadata=details.metadata if details else {},
        )

    async def pay_order(
        self,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> PurchaseOrderRead:
        """Atomically pay a billed PO and emit `purchasing.order.paid` (DR AP / CR Cash)."""
        async with self._pg.session() as session, session.begin():
            order = await PurchaseOrderRepository(session).get_by_id(
                tenant_id, order_id, for_update=True
            )
            if order is None:
                raise LookupError(f"Purchase order '{order_id}' not found.")
            if order.status != "billed":
                raise ValueError(f"Only billed POs can be paid (got '{order.status}').")

            now = datetime.now(UTC)
            order.status = "paid"
            order.paid_at = now
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=PO_PAID,
                    aggregate_type="purchase_order",
                    aggregate_id=order.id,
                    tenant_id=tenant_id,
                    payload={
                        "order_id": str(order.id),
                        "tenant_id": str(tenant_id),
                        "po_number": order.po_number,
                        "paid_date": now.date().isoformat(),
                        "vendor_code": order.vendor_code,
                        "vendor_name": order.vendor_name,
                        "currency": order.currency,
                        "total_amount": str(order.total_amount),
                    },
                ),
                notify=notify,
            )

        if record_audit:
            await self._audit.record(
                module="purchasing",
                action="order.paid",
                resource_type="purchase_order",
                resource_id=order.id,
                summary=(
                    f"Paid vendor bill for {order.po_number} "
                    f"({order.currency} {order.total_amount:.2f})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"status": "paid", "total_amount": str(order.total_amount)},
            )

        details_map = await self._mongo.get_details_by_order_ids([order.id])
        details = details_map.get(order.id)
        return _to_po_read(
            order,
            notes=details.notes if details else "",
            metadata=details.metadata if details else {},
        )

    async def list_orders(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[PurchaseOrderRead]:
        async with self._pg.session() as session:
            orders = await PurchaseOrderRepository(session).list_for_tenant(tenant_id, limit=limit)
        details_map = await self._mongo.get_details_by_order_ids([o.id for o in orders])
        return [
            _to_po_read(
                o,
                notes=details_map[o.id].notes if o.id in details_map else "",
                metadata=details_map[o.id].metadata if o.id in details_map else {},
            )
            for o in orders
        ]

    async def sync_item_projection(self, event: DomainEvent) -> None:
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._mongo.upsert_item_projection(
            item_id=uuid.UUID(str(p["item_id"])),
            tenant_id=tenant_id,
            sku=str(p["sku"]),
            name=str(p["name"]),
            item_type=str(p.get("item_type", "product")),
            base_price=str(p.get("base_price", "0.00")),
            currency=str(p.get("currency", "USD")),
            source_event_id=event.event_id,
        )

    async def sync_vendor_projection(self, event: DomainEvent) -> None:
        p = event.payload
        partner_type = str(p.get("partner_type", "customer"))
        if partner_type == "customer":
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._mongo.upsert_vendor_projection(
            partner_id=uuid.UUID(str(p["partner_id"])),
            tenant_id=tenant_id,
            code=str(p["code"]),
            name=str(p["name"]),
            partner_type=partner_type,
            source_event_id=event.event_id,
        )

    async def sync_low_stock_alert(self, event: DomainEvent) -> None:
        """Create or update an open reorder alert when inventory drops to/below reorder level."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        await self._mongo.upsert_reorder_alert(
            item_id=uuid.UUID(str(p["item_id"])),
            tenant_id=tenant_id,
            sku=str(p["sku"]),
            name=str(p.get("name", p["sku"])),
            on_hand=str(p["on_hand"]),
            reorder_level=str(p["reorder_level"]),
            source_event_id=event.event_id,
        )

    async def sync_stock_adjusted(self, event: DomainEvent) -> None:
        """Auto-resolve open reorder alerts when stock rises above reorder level."""
        p = event.payload
        if "reorder_level" not in p or "on_hand" not in p:
            return
        on_hand = Decimal(str(p["on_hand"]))
        reorder_level = Decimal(str(p["reorder_level"]))
        if on_hand > reorder_level:
            await self._mongo.resolve_reorder_alerts(
                item_id=uuid.UUID(str(p["item_id"])),
                on_hand=str(on_hand),
            )

    async def list_reorder_alerts(
        self, tenant_id: uuid.UUID, *, include_resolved: bool = False
    ) -> list[dict[str, object]]:
        docs = await self._mongo.list_reorder_alerts(tenant_id, include_resolved=include_resolved)
        return [
            {
                "id": str(d.item_id),
                "sku": d.sku,
                "name": d.name,
                "on_hand": d.on_hand,
                "reorder_level": d.reorder_level,
                "status": "resolved" if d.resolved else "open",
                "updated_at": d.updated_at.isoformat(timespec="seconds"),
            }
            for d in docs
        ]

    async def list_item_options(self, tenant_id: uuid.UUID) -> list[PurchaseItemOption]:
        docs = await self._mongo.list_items(tenant_id)
        return [
            PurchaseItemOption(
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

    async def list_vendor_options(self, tenant_id: uuid.UUID) -> list[PurchaseVendorOption]:
        docs = await self._mongo.list_vendors(tenant_id)
        return [
            PurchaseVendorOption(
                partner_id=d.partner_id,
                code=d.code,
                name=d.name,
                partner_type=d.partner_type,
                synced_at=d.synced_at,
            )
            for d in docs
        ]
