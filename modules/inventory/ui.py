"""NiceGUI views for the inventory module (stock balances, receipts, and movements)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from nicegui import ui
from pydantic import ValidationError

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
from modules.inventory.schemas import StockAdjustInput, StockReceiveInput
from modules.inventory.services import InventoryService


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for inventory."""

    @ui.page("/inventory")
    async def inventory_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("inventory")
        if not can_access_module(
            user.permissions,
            "inventory",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to inventory").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = InventoryService(get_postgres_manager())
        items = await service.list_items(user.tenant_id)
        movements = await service.list_movements(user.tenant_id)
        can_write = has_permission(
            user.permissions, "inventory:stock:write", is_superuser=user.is_superuser
        )

        item_opts = {str(i.item_id): f"{i.sku} — {i.name} (on hand: {i.on_hand})" for i in items}

        # Dialog: Receive Stock
        with ui.dialog() as receive_dialog, ui.card().classes("w-full max-w-md p-6"):
            ui.label("Receive Stock").classes("text-lg font-semibold mb-2")
            rcv_item = (
                ui.select(item_opts, value=next(iter(item_opts), None), label="Item *")
                .props("outlined dense")
                .classes("w-full")
            )
            rcv_qty = (
                ui.number("Quantity *", value=10.0, min=0.01, format="%.2f")
                .props("outlined dense")
                .classes("w-full")
            )
            rcv_ref = ui.input("Reference (e.g. PO-001)").props("outlined dense").classes("w-full")
            rcv_notes = ui.input("Notes").props("outlined dense").classes("w-full")

            async def _submit_receive() -> None:
                if not rcv_item.value:
                    notify_error("No tracked product items available yet.")
                    return
                try:
                    await service.receive_stock(
                        tenant_id=user.tenant_id,
                        item_id=uuid.UUID(rcv_item.value),
                        data=StockReceiveInput(
                            quantity=Decimal(str(rcv_qty.value or 0)).quantize(Decimal("0.01")),
                            reference=(rcv_ref.value or "").strip() or None,
                            notes=(rcv_notes.value or "").strip(),
                        ),
                        actor=user,
                    )
                except (ValidationError, ValueError, LookupError) as exc:
                    notify_error(str(exc))
                    return
                notify_success("Stock receipt recorded.")
                receive_dialog.close()
                ui.navigate.to("/inventory")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=receive_dialog.close).props("flat")
                ui.button("Post Receipt", on_click=_submit_receive, color="primary")

        # Dialog: Adjust / Reorder / Location
        with ui.dialog() as adjust_dialog, ui.card().classes("w-full max-w-md p-6"):
            ui.label("Adjust Stock & Location").classes("text-lg font-semibold mb-2")
            adj_item = (
                ui.select(item_opts, value=next(iter(item_opts), None), label="Item *")
                .props("outlined dense")
                .classes("w-full")
            )
            adj_delta = (
                ui.number("Quantity Delta (+/-)", value=0.0, format="%.2f")
                .props("outlined dense")
                .classes("w-full")
            )
            adj_reorder = (
                ui.number("Reorder Level (optional)", value=None, min=0.0, format="%.2f")
                .props("outlined dense")
                .classes("w-full")
            )
            with ui.row().classes("w-full gap-2"):
                adj_wh = ui.input("Warehouse (Mongo)").props("outlined dense").classes("flex-1")
                adj_bin = ui.input("Bin Location").props("outlined dense").classes("flex-1")
            adj_notes = ui.input("Notes").props("outlined dense").classes("w-full")

            async def _submit_adjust() -> None:
                if not adj_item.value:
                    notify_error("No tracked product items available yet.")
                    return
                try:
                    reorder = (
                        Decimal(str(adj_reorder.value)).quantize(Decimal("0.01"))
                        if adj_reorder.value is not None
                        else None
                    )
                    await service.adjust_stock(
                        tenant_id=user.tenant_id,
                        item_id=uuid.UUID(adj_item.value),
                        data=StockAdjustInput(
                            quantity_delta=Decimal(str(adj_delta.value or 0)).quantize(
                                Decimal("0.01")
                            ),
                            reorder_level=reorder,
                            warehouse=(adj_wh.value or "").strip() or None,
                            bin_location=(adj_bin.value or "").strip() or None,
                            notes=(adj_notes.value or "").strip(),
                        ),
                        actor=user,
                    )
                except (ValidationError, ValueError, LookupError) as exc:
                    notify_error(str(exc))
                    return
                notify_success("Stock & location updated.")
                adjust_dialog.close()
                ui.navigate.to("/inventory")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=adjust_dialog.close).props("flat")
                ui.button("Save Adjustment", on_click=_submit_adjust, color="primary")

        total_units = sum((i.on_hand for i in items), Decimal("0.00"))
        low_count = sum(1 for i in items if i.low_stock)

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Inventory",
            active_route="/inventory",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Tracked SKUs", len(items), icon="warehouse")
                kpi_card("Total Units", f"{total_units:,.2f}", icon="inventory")
                kpi_card("Low Stock Alerts", low_count, icon="warning")
                kpi_card("Movements", len(movements), icon="swap_horiz")

            with ui.tabs().classes("w-full") as tabs:
                balances_tab = ui.tab("Stock Balances", icon="warehouse")
                ledger_tab = ui.tab("Movement Ledger", icon="swap_horiz")

            with ui.tab_panels(tabs, value=balances_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(balances_tab).classes("p-0 pt-3 gap-3"):
                    if can_write:
                        with ui.row().classes("justify-end w-full gap-2 mb-2"):
                            ui.button(
                                "Adjust / Location",
                                icon="tune",
                                on_click=adjust_dialog.open,
                            ).props("outline")
                            ui.button(
                                "Receive Stock",
                                icon="add_box",
                                on_click=receive_dialog.open,
                            )

                    if not items:
                        empty_state(
                            "warehouse",
                            "No tracked product SKUs yet",
                            "Create a product item in Master Data (services are skipped).",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "sku", "label": "SKU", "field": "sku", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {
                                    "name": "on_hand",
                                    "label": "On Hand",
                                    "field": "on_hand",
                                    "align": "right",
                                },
                                {
                                    "name": "reorder",
                                    "label": "Reorder",
                                    "field": "reorder",
                                    "align": "right",
                                },
                                {
                                    "name": "location",
                                    "label": "Warehouse / Bin",
                                    "field": "location",
                                    "align": "left",
                                },
                                {
                                    "name": "status",
                                    "label": "Status",
                                    "field": "status",
                                    "align": "left",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(i.id),
                                    "sku": i.sku,
                                    "name": i.name,
                                    "on_hand": f"{i.on_hand:,.2f} {i.unit_of_measure}",
                                    "reorder": f"{i.reorder_level:,.2f}",
                                    "location": (
                                        f"{i.warehouse} / {i.bin_location}"
                                        if i.bin_location
                                        else i.warehouse
                                    ),
                                    "status": (
                                        "negative"
                                        if i.on_hand < 0
                                        else ("low" if i.low_stock else "ok")
                                    ),
                                }
                                for i in items
                            ],
                        )

                with ui.tab_panel(ledger_tab).classes("p-0 pt-3 gap-3"):
                    if not movements:
                        empty_state(
                            "swap_horiz",
                            "No stock movements yet",
                            "Receipts, adjustments, and invoiced sales orders appear here.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "sku", "label": "SKU", "field": "sku", "align": "left"},
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "delta",
                                    "label": "Qty Delta",
                                    "field": "delta",
                                    "align": "right",
                                },
                                {
                                    "name": "reference",
                                    "label": "Reference",
                                    "field": "reference",
                                    "align": "left",
                                },
                                {
                                    "name": "notes",
                                    "label": "Notes",
                                    "field": "notes",
                                    "align": "left",
                                },
                                {
                                    "name": "occurred",
                                    "label": "Occurred",
                                    "field": "occurred",
                                    "align": "left",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(m.id),
                                    "sku": m.sku,
                                    "type": m.movement_type,
                                    "delta": f"{m.quantity_delta:+,.2f}",
                                    "reference": m.reference or "-",
                                    "notes": m.notes or "-",
                                    "occurred": m.occurred_at.isoformat(timespec="seconds"),
                                }
                                for m in movements
                            ],
                        )
