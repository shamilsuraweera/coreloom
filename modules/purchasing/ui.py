"""NiceGUI views for the purchasing module (Procure-to-Pay workflow)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal, cast

from nicegui import ui
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from core.database import get_postgres_manager
from core.rbac import can_access_module, has_permission
from core.ui.components import (
    data_table,
    empty_state,
    kpi_card,
    notify_error,
    notify_success,
)
from core.ui.shell import CoreContext, get_current_ui_user, get_tenant_name, render_shell
from modules.purchasing.schemas import PurchaseOrderCreate, PurchaseOrderLineInput
from modules.purchasing.services import PurchasingService


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for purchasing."""

    @ui.page("/purchasing")
    async def purchasing_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("purchasing")
        if not can_access_module(
            user.permissions,
            "purchasing",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to purchasing").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = PurchasingService(get_postgres_manager())
        orders = await service.list_orders(user.tenant_id)
        vendors = await service.list_vendor_options(user.tenant_id)
        items = await service.list_item_options(user.tenant_id)
        alerts = await service.list_reorder_alerts(user.tenant_id)

        can_write = has_permission(
            user.permissions, "purchasing:order:write", is_superuser=user.is_superuser
        )
        can_receive = has_permission(
            user.permissions, "purchasing:order:receive", is_superuser=user.is_superuser
        )
        can_bill = has_permission(
            user.permissions, "purchasing:order:bill", is_superuser=user.is_superuser
        )
        can_pay = has_permission(
            user.permissions, "purchasing:order:pay", is_superuser=user.is_superuser
        )

        vendor_by_id = {str(v.partner_id): v for v in vendors}
        item_by_id = {str(i.item_id): i for i in items}
        vendor_opts = {str(v.partner_id): f"{v.code} — {v.name}" for v in vendors}
        item_opts = {
            str(i.item_id): f"{i.sku} — {i.name} ({i.currency} {i.base_price})" for i in items
        }

        # Dialog: Create Purchase Order
        with ui.dialog() as po_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Create Purchase Order").classes("text-lg font-semibold mb-2")
            pnum_in = (
                ui.input("PO Number *", value=f"PO-{len(orders) + 1:04d}")
                .props("outlined dense")
                .classes("w-full")
            )
            vendor_in = (
                ui.select(
                    vendor_opts,
                    value=next(iter(vendor_opts), None),
                    label="Vendor (synced from Master Data) *",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            item_in = (
                ui.select(
                    item_opts,
                    value=next(iter(item_opts), None),
                    label="Item (synced from Master Data) *",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            with ui.row().classes("w-full gap-2"):
                qty_in = (
                    ui.number("Quantity *", value=5.0, min=0.01, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                cost_in = (
                    ui.number("Unit Cost *", value=0.0, min=0.0, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
            notes_in = (
                ui.textarea("Notes (stored in MongoDB)")
                .props("outlined dense rows=2")
                .classes("w-full")
            )

            def _sync_default_cost() -> None:
                if item_in.value and item_in.value in item_by_id:
                    cost_in.value = float(item_by_id[item_in.value].base_price)

            item_in.on_value_change(lambda _e: _sync_default_cost())
            _sync_default_cost()

            async def _save_po() -> None:
                if not vendor_in.value or not item_in.value:
                    notify_error("Create a vendor and item in Master Data first.")
                    return
                vendor = vendor_by_id[vendor_in.value]
                item = item_by_id[item_in.value]
                item_type = cast(
                    Literal["product", "service"],
                    item.item_type if item.item_type in ("product", "service") else "product",
                )
                try:
                    payload = PurchaseOrderCreate(
                        po_number=pnum_in.value or "",
                        vendor_id=vendor.partner_id,
                        vendor_code=vendor.code,
                        vendor_name=vendor.name,
                        order_date=date.today(),
                        currency=item.currency,
                        notes=(notes_in.value or "").strip(),
                        lines=[
                            PurchaseOrderLineInput(
                                item_id=item.item_id,
                                sku=item.sku,
                                item_name=item.name,
                                item_type=item_type,
                                quantity=Decimal(str(qty_in.value or 0)).quantize(Decimal("0.01")),
                                unit_cost=Decimal(str(cost_in.value or 0)).quantize(
                                    Decimal("0.01")
                                ),
                            )
                        ],
                    )
                    await service.create_order(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError) as exc:
                    notify_error(str(exc))
                    return
                except IntegrityError:
                    notify_error("A PO with that number already exists.")
                    return
                notify_success(f"Created draft PO {payload.po_number}.")
                po_dialog.close()
                ui.navigate.to("/purchasing")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=po_dialog.close).props("flat")
                ui.button("Save Draft PO", on_click=_save_po, color="primary")

        billed_total = sum(
            (o.total_amount for o in orders if o.status in ("billed", "paid")), Decimal("0.00")
        )
        paid_total = sum((o.total_amount for o in orders if o.status == "paid"), Decimal("0.00"))
        draft_count = sum(1 for o in orders if o.status == "draft")
        received_count = sum(1 for o in orders if o.status == "received")

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Purchasing",
            active_route="/purchasing",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Total POs", len(orders), icon="shopping_bag")
                kpi_card("Draft POs", draft_count, icon="edit_note")
                kpi_card("Received (Unbilled)", received_count, icon="local_shipping")
                kpi_card(
                    "Billed Total",
                    f"${billed_total:,.2f}",
                    icon="payments",
                    hint=f"Paid: ${paid_total:,.2f}",
                )

            with ui.tabs().classes("w-full") as tabs:
                orders_tab = ui.tab("Purchase Orders", icon="shopping_bag")
                alerts_tab = ui.tab(f"Reorder Alerts ({len(alerts)})", icon="warning")
                synced_tab = ui.tab("Synced Master Data", icon="sync")

            with ui.tab_panels(tabs, value=orders_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(orders_tab).classes("p-0 pt-3 gap-3"):
                    if can_write:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button("New Purchase Order", icon="add", on_click=po_dialog.open)

                    if not orders:
                        empty_state(
                            "shopping_bag",
                            "No purchase orders yet",
                            "Create a PO, receive goods (adds stock), then bill it (posts AP).",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "po_number",
                                    "label": "PO #",
                                    "field": "po_number",
                                    "align": "left",
                                },
                                {
                                    "name": "vendor",
                                    "label": "Vendor",
                                    "field": "vendor",
                                    "align": "left",
                                },
                                {"name": "date", "label": "Date", "field": "date", "align": "left"},
                                {
                                    "name": "total",
                                    "label": "Total",
                                    "field": "total",
                                    "align": "right",
                                },
                                {
                                    "name": "status",
                                    "label": "Status",
                                    "field": "status",
                                    "align": "left",
                                },
                                {
                                    "name": "notes",
                                    "label": "Notes",
                                    "field": "notes",
                                    "align": "left",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(o.id),
                                    "po_number": o.po_number,
                                    "vendor": f"{o.vendor_code} — {o.vendor_name}",
                                    "date": o.order_date.isoformat(),
                                    "total": f"{o.currency} {o.total_amount:,.2f}",
                                    "status": o.status,
                                    "notes": o.notes or "-",
                                }
                                for o in orders
                            ],
                        )

                        actionable = [
                            o for o in orders if o.status in ("draft", "received", "billed")
                        ]
                        if actionable:
                            with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                                ui.label(
                                    "Workflow Actions (Inventory & Accounting sync via Outbox)"
                                ).classes("text-sm font-semibold text-slate-700 mb-2")
                                for po in actionable:
                                    with ui.row().classes(
                                        "items-center justify-between w-full flex-wrap gap-2 py-1"
                                    ):
                                        ui.label(
                                            f"{po.po_number} · {po.vendor_name} · "
                                            f"{po.currency} {po.total_amount:,.2f} [{po.status}]"
                                        ).classes("text-sm text-slate-700")
                                        with ui.row().classes("gap-1"):
                                            if can_receive and po.status == "draft":

                                                async def _rcv(oid: uuid.UUID = po.id) -> None:
                                                    await service.receive_order(
                                                        tenant_id=user.tenant_id,
                                                        order_id=oid,
                                                        actor=user,
                                                    )
                                                    notify_success(
                                                        "Received & emitted order.received."
                                                    )
                                                    ui.navigate.to("/purchasing")

                                                ui.button(
                                                    "Receive Goods",
                                                    icon="local_shipping",
                                                    on_click=_rcv,
                                                    color="indigo",
                                                ).props("dense")
                                            if can_bill and po.status == "received":

                                                async def _bill(oid: uuid.UUID = po.id) -> None:
                                                    await service.bill_order(
                                                        tenant_id=user.tenant_id,
                                                        order_id=oid,
                                                        actor=user,
                                                    )
                                                    notify_success("Billed & emitted order.billed.")
                                                    ui.navigate.to("/purchasing")

                                                ui.button(
                                                    "Create Bill (Post AP)",
                                                    icon="receipt_long",
                                                    on_click=_bill,
                                                    color="primary",
                                                ).props("dense")
                                            if can_pay and po.status == "billed":

                                                async def _pay(oid: uuid.UUID = po.id) -> None:
                                                    await service.pay_order(
                                                        tenant_id=user.tenant_id,
                                                        order_id=oid,
                                                        actor=user,
                                                    )
                                                    notify_success("Paid & emitted order.paid.")
                                                    ui.navigate.to("/purchasing")

                                                ui.button(
                                                    "Pay Vendor Bill",
                                                    icon="payments",
                                                    on_click=_pay,
                                                    color="positive",
                                                ).props("dense")

                with ui.tab_panel(alerts_tab).classes("p-0 pt-3 gap-3"):
                    if not alerts:
                        empty_state(
                            "check_circle",
                            "No open reorder alerts",
                            "Low-stock alerts from Inventory appear here and resolve on restock.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "sku", "label": "SKU", "field": "sku", "align": "left"},
                                {"name": "name", "label": "Item", "field": "name", "align": "left"},
                                {
                                    "name": "on_hand",
                                    "label": "On Hand",
                                    "field": "on_hand",
                                    "align": "right",
                                },
                                {
                                    "name": "reorder_level",
                                    "label": "Reorder",
                                    "field": "reorder_level",
                                    "align": "right",
                                },
                                {
                                    "name": "status",
                                    "label": "Status",
                                    "field": "status",
                                    "align": "left",
                                },
                                {
                                    "name": "updated_at",
                                    "label": "Updated",
                                    "field": "updated_at",
                                    "align": "left",
                                },
                            ],
                            rows=alerts,
                        )

                with ui.tab_panel(synced_tab).classes("p-0 pt-3 gap-4"):
                    ui.label("Synced Vendors from master_data (MongoDB)").classes(
                        "text-sm font-semibold text-slate-700"
                    )
                    if not vendors:
                        empty_state(
                            "groups",
                            "No synced vendors yet",
                            "Create a vendor (or 'both') partner in Master Data.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "code", "label": "Code", "field": "code", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "synced",
                                    "label": "Synced At",
                                    "field": "synced",
                                    "align": "left",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(v.partner_id),
                                    "code": v.code,
                                    "name": v.name,
                                    "type": v.partner_type,
                                    "synced": v.synced_at.isoformat(timespec="seconds"),
                                }
                                for v in vendors
                            ],
                        )

                    ui.label("Synced Catalog Items from master_data (MongoDB)").classes(
                        "text-sm font-semibold text-slate-700 mt-4"
                    )
                    if not items:
                        empty_state(
                            "inventory_2",
                            "No synced items yet",
                            "Create an item in Master Data to purchase it here.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "sku", "label": "SKU", "field": "sku", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "price",
                                    "label": "Ref Price",
                                    "field": "price",
                                    "align": "right",
                                },
                                {
                                    "name": "synced",
                                    "label": "Synced At",
                                    "field": "synced",
                                    "align": "left",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(i.item_id),
                                    "sku": i.sku,
                                    "name": i.name,
                                    "type": i.item_type,
                                    "price": f"{i.currency} {i.base_price}",
                                    "synced": i.synced_at.isoformat(timespec="seconds"),
                                }
                                for i in items
                            ],
                        )
