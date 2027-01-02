"""Domain services for ACID stock balances, movement ledger, and event-driven deductions."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.inventory.models_pg import StockItem, StockMovement
from modules.inventory.repositories import (
    StockItemRepository,
    StockMetaRepository,
    StockMovementRepository,
)
from modules.inventory.schemas import (
    MovementType,
    StockAdjustInput,
    StockItemRead,
    StockMovementRead,
    StockReceiveInput,
)

STOCK_ADJUSTED = "inventory.stock.adjusted"
STOCK_LOW = "inventory.stock.low"


class InventoryService:
    """Coordinates PostgreSQL stock ledger, MongoDB warehouse meta, and outbox events."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._meta = StockMetaRepository()
        self._audit = AuditService()

    @staticmethod
    def _to_read(
        item: StockItem,
        *,
        warehouse: str = "MAIN",
        bin_location: str = "",
        attributes: dict[str, object] | None = None,
    ) -> StockItemRead:
        return StockItemRead(
            id=item.id,
            item_id=item.item_id,
            tenant_id=item.tenant_id,
            sku=item.sku,
            name=item.name,
            unit_of_measure=item.unit_of_measure,
            on_hand=item.on_hand,
            reorder_level=item.reorder_level,
            low_stock=item.on_hand <= item.reorder_level,
            warehouse=warehouse,
            bin_location=bin_location,
            attributes=dict(attributes or {}),
            updated_at=item.updated_at,
        )

    async def sync_item_created(self, event: DomainEvent) -> None:
        """Register a tracked zero-balance SKU when a `product` item is created."""
        p = event.payload
        if str(p.get("item_type", "product")) != "product":
            return
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        item_id = uuid.UUID(str(p["item_id"]))

        async with self._pg.session() as session, session.begin():
            repo = StockItemRepository(session)
            existing = await repo.get_by_item_id(tenant_id, item_id)
            if existing is None:
                await repo.add(
                    StockItem(
                        tenant_id=tenant_id,
                        item_id=item_id,
                        sku=str(p["sku"]),
                        name=str(p["name"]),
                        unit_of_measure=str(p.get("unit_of_measure", "unit")),
                        on_hand=Decimal("0.00"),
                        reorder_level=Decimal("0.00"),
                    )
                )

        existing_meta = await self._meta.get_by_item_ids([item_id])
        if item_id not in existing_meta:
            await self._meta.upsert(tenant_id=tenant_id, item_id=item_id)

    async def _apply_movement(
        self,
        *,
        tenant_id: uuid.UUID,
        item_id: uuid.UUID,
        movement_type: MovementType,
        quantity_delta: Decimal,
        reference: str | None = None,
        notes: str = "",
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        idempotent_ref: bool = False,
    ) -> StockItem | None:
        async with self._pg.session() as session, session.begin():
            item_repo = StockItemRepository(session)
            move_repo = StockMovementRepository(session)
            item = await item_repo.get_by_item_id(tenant_id, item_id, for_update=True)
            if item is None:
                return None

            if (
                idempotent_ref
                and reference
                and await move_repo.exists_for_reference(
                    tenant_id=tenant_id,
                    stock_item_id=item.id,
                    movement_type=movement_type,
                    reference=reference,
                )
            ):
                return item

            previous_on_hand = item.on_hand
            item.on_hand = (item.on_hand + quantity_delta).quantize(Decimal("0.01"))
            await move_repo.add(
                StockMovement(
                    tenant_id=tenant_id,
                    stock_item_id=item.id,
                    movement_type=movement_type,
                    quantity_delta=quantity_delta,
                    reference=reference,
                    notes=notes,
                    created_by=actor.user_id if actor else None,
                )
            )
            await session.flush()

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=STOCK_ADJUSTED,
                    aggregate_type="stock_item",
                    aggregate_id=item.id,
                    tenant_id=tenant_id,
                    payload={
                        "item_id": str(item.item_id),
                        "sku": item.sku,
                        "name": item.name,
                        "movement_type": movement_type,
                        "quantity_delta": str(quantity_delta),
                        "on_hand": str(item.on_hand),
                        "reorder_level": str(item.reorder_level),
                        "reference": reference,
                    },
                ),
                notify=notify,
            )

            if quantity_delta < 0 and item.on_hand <= item.reorder_level:
                await enqueue_event(
                    session,
                    DomainEvent(
                        event_type=STOCK_LOW,
                        aggregate_type="stock_item",
                        aggregate_id=item.id,
                        tenant_id=tenant_id,
                        payload={
                            "item_id": str(item.item_id),
                            "sku": item.sku,
                            "name": item.name,
                            "previous_on_hand": str(previous_on_hand),
                            "on_hand": str(item.on_hand),
                            "reorder_level": str(item.reorder_level),
                        },
                    ),
                    notify=notify,
                )
            return item

    async def receive_stock(
        self,
        *,
        tenant_id: uuid.UUID,
        item_id: uuid.UUID,
        data: StockReceiveInput,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> StockItemRead:
        item = await self._apply_movement(
            tenant_id=tenant_id,
            item_id=item_id,
            movement_type="receipt",
            quantity_delta=data.quantity,
            reference=data.reference,
            notes=data.notes,
            actor=actor,
            notify=notify,
        )
        if item is None:
            raise LookupError(f"Tracked stock item '{item_id}' not found.")

        if record_audit:
            await self._audit.record(
                module="inventory",
                action="stock.received",
                resource_type="stock_item",
                resource_id=item.id,
                summary=f"Received {data.quantity} of {item.sku} (on hand: {item.on_hand})",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={"sku": item.sku, "on_hand": str(item.on_hand)},
            )

        meta_map = await self._meta.get_by_item_ids([item_id])
        meta = meta_map.get(item_id)
        return self._to_read(
            item,
            warehouse=meta.warehouse if meta else "MAIN",
            bin_location=meta.bin_location if meta else "",
            attributes=meta.attributes if meta else {},
        )

    async def adjust_stock(
        self,
        *,
        tenant_id: uuid.UUID,
        item_id: uuid.UUID,
        data: StockAdjustInput,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
        record_audit: bool = True,
    ) -> StockItemRead:
        item: StockItem | None = None
        if data.quantity_delta != 0:
            item = await self._apply_movement(
                tenant_id=tenant_id,
                item_id=item_id,
                movement_type="adjustment",
                quantity_delta=data.quantity_delta,
                reference=data.reference,
                notes=data.notes,
                actor=actor,
                notify=notify,
            )

        async with self._pg.session() as session, session.begin():
            existing = await StockItemRepository(session).get_by_item_id(
                tenant_id, item_id, for_update=True
            )
            if existing is None:
                raise LookupError(f"Tracked stock item '{item_id}' not found.")
            if data.reorder_level is not None:
                existing.reorder_level = data.reorder_level
            item = existing

        meta_map = await self._meta.get_by_item_ids([item_id])
        current_meta = meta_map.get(item_id)
        if data.warehouse is not None or data.bin_location is not None:
            current_meta = await self._meta.upsert(
                tenant_id=tenant_id,
                item_id=item_id,
                warehouse=data.warehouse or (current_meta.warehouse if current_meta else "MAIN"),
                bin_location=(
                    data.bin_location
                    if data.bin_location is not None
                    else (current_meta.bin_location if current_meta else "")
                ),
            )

        if record_audit:
            await self._audit.record(
                module="inventory",
                action="stock.adjusted",
                resource_type="stock_item",
                resource_id=item.id,
                summary=(
                    f"Updated {item.sku} (on hand: {item.on_hand}, reorder: {item.reorder_level})"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "sku": item.sku,
                    "on_hand": str(item.on_hand),
                    "reorder_level": str(item.reorder_level),
                },
            )

        return self._to_read(
            item,
            warehouse=current_meta.warehouse if current_meta else "MAIN",
            bin_location=current_meta.bin_location if current_meta else "",
            attributes=current_meta.attributes if current_meta else {},
        )

    async def handle_sales_invoice(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
    ) -> int:
        """Deduct stock idempotently for every `product` line on an invoiced sales order."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        order_number = str(p.get("order_number", ""))
        lines = p.get("lines") or []
        deducted = 0

        for line in lines:
            if str(line.get("item_type", "product")) != "product":
                continue
            qty = Decimal(str(line["quantity"])).quantize(Decimal("0.01"))
            if qty <= 0:
                continue
            item_id = uuid.UUID(str(line["item_id"]))
            result = await self._apply_movement(
                tenant_id=tenant_id,
                item_id=item_id,
                movement_type="sale_issue",
                quantity_delta=-qty,
                reference=order_number,
                notes=f"Auto-issued for invoiced order {order_number}",
                notify=notify,
                idempotent_ref=True,
            )
            if result is not None:
                deducted += 1
        return deducted

    async def handle_purchase_receipt(
        self,
        event: DomainEvent,
        *,
        notify: bool = True,
    ) -> int:
        """Receive stock idempotently for every `product` line on a received purchase order."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        po_number = str(p.get("po_number", ""))
        lines = p.get("lines") or []
        received = 0

        for line in lines:
            if str(line.get("item_type", "product")) != "product":
                continue
            qty = Decimal(str(line["quantity"])).quantize(Decimal("0.01"))
            if qty <= 0:
                continue
            item_id = uuid.UUID(str(line["item_id"]))
            result = await self._apply_movement(
                tenant_id=tenant_id,
                item_id=item_id,
                movement_type="receipt",
                quantity_delta=qty,
                reference=po_number,
                notes=f"Auto-received from PO {po_number}",
                notify=notify,
                idempotent_ref=True,
            )
            if result is not None:
                received += 1
        return received

    async def list_items(self, tenant_id: uuid.UUID, *, limit: int = 200) -> list[StockItemRead]:
        async with self._pg.session() as session:
            items = await StockItemRepository(session).list_for_tenant(tenant_id, limit=limit)
        meta_map = await self._meta.get_by_item_ids([i.item_id for i in items])
        return [
            self._to_read(
                i,
                warehouse=meta_map[i.item_id].warehouse if i.item_id in meta_map else "MAIN",
                bin_location=meta_map[i.item_id].bin_location if i.item_id in meta_map else "",
                attributes=meta_map[i.item_id].attributes if i.item_id in meta_map else {},
            )
            for i in items
        ]

    async def list_movements(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[StockMovementRead]:
        async with self._pg.session() as session:
            moves = await StockMovementRepository(session).list_for_tenant(tenant_id, limit=limit)
        return [
            StockMovementRead(
                id=m.id,
                stock_item_id=m.stock_item_id,
                sku=m.stock_item.sku,
                item_name=m.stock_item.name,
                movement_type=cast(MovementType, m.movement_type),
                quantity_delta=m.quantity_delta,
                reference=m.reference,
                notes=m.notes,
                occurred_at=m.occurred_at,
            )
            for m in moves
        ]
