"""NiceGUI views for the sales module (orders, invoicing, and synced master_data catalog)."""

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
from modules.sales.schemas import OrderCreate, OrderLineInput
from modules.sales.services import SalesService


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for sales."""

    @ui.page("/sales")
    async def sales_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("sales")
        if not can_access_module(
            user.permissions,
            "sales",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to sales").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = SalesService(get_postgres_manager())
        orders = await service.list_orders(user.tenant_id)
        customers = await service.list_customer_options(user.tenant_id)
        items = await service.list_item_options(user.tenant_id)
        won_deals = await service.list_won_deals(user.tenant_id)

        can_write = has_permission(
            user.permissions, "sales:order:write", is_superuser=user.is_superuser
        )
        can_invoice = has_permission(
            user.permissions, "sales:order:invoice", is_superuser=user.is_superuser
        )
        can_pay = has_permission(
            user.permissions, "sales:order:pay", is_superuser=user.is_superuser
        )

        customer_by_id = {str(c.partner_id): c for c in customers}
        item_by_id = {str(i.item_id): i for i in items}
        customer_opts = {str(c.partner_id): f"{c.code} — {c.name}" for c in customers}
        item_opts = {
            str(i.item_id): f"{i.sku} — {i.name} ({i.currency} {i.base_price})" for i in items
        }

        # Dialog: Create Sales Order
        with ui.dialog() as order_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Create Sales Order").classes("text-lg font-semibold mb-2")
            onum_in = (
                ui.input("Order Number *", value=f"SO-{len(orders) + 1:04d}")
                .props("outlined dense")
                .classes("w-full")
            )
            cust_in = (
                ui.select(
                    customer_opts,
                    value=next(iter(customer_opts), None),
                    label="Customer (synced from Master Data) *",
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
                    ui.number("Quantity *", value=1.0, min=0.01, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                price_in = (
                    ui.number("Unit Price *", value=0.0, min=0.0, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
            notes_in = (
                ui.textarea("Notes (stored in MongoDB)")
                .props("outlined dense rows=2")
                .classes("w-full")
            )

            def _sync_default_price() -> None:
                if item_in.value and item_in.value in item_by_id:
                    price_in.value = float(item_by_id[item_in.value].base_price)

            item_in.on_value_change(lambda _e: _sync_default_price())
            _sync_default_price()

            async def _save_order() -> None:
                if not cust_in.value or not item_in.value:
                    notify_error("Create a customer and item in Master Data first.")
                    return
                cust = customer_by_id[cust_in.value]
                item = item_by_id[item_in.value]
                item_type = cast(
                    Literal["product", "service"],
                    item.item_type if item.item_type in ("product", "service") else "product",
                )
                try:
                    payload = OrderCreate(
                        order_number=onum_in.value or "",
                        customer_id=cust.partner_id,
                        customer_code=cust.code,
                        customer_name=cust.name,
                        order_date=date.today(),
                        currency=item.currency,
                        notes=(notes_in.value or "").strip(),
                        lines=[
                            OrderLineInput(
                                item_id=item.item_id,
                                sku=item.sku,
                                item_name=item.name,
                                item_type=item_type,
                                quantity=Decimal(str(qty_in.value or 0)).quantize(Decimal("0.01")),
                                unit_price=Decimal(str(price_in.value or 0)).quantize(
                                    Decimal("0.01")
                                ),
                            )
                        ],
                    )
                    await service.create_order(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError) as exc:
                    notify_error(f"Invalid order: {exc}")
                    return
                except IntegrityError:
                    notify_error("An order with that number already exists.")
                    return
                notify_success(f"Created draft order {payload.order_number}.")
                order_dialog.close()
                ui.navigate.to("/sales")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=order_dialog.close).props("flat")
                ui.button("Save Draft Order", on_click=_save_order, color="primary")

        invoiced_revenue = sum(
            (o.total_amount for o in orders if o.status in ("invoiced", "paid")),
            Decimal("0.00"),
        )
        collected_cash = sum(
            (o.total_amount for o in orders if o.status == "paid"),
            Decimal("0.00"),
        )
        draft_count = sum(1 for o in orders if o.status == "draft")

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Sales",
            active_route="/sales",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Total Orders", len(orders), icon="shopping_cart")
                kpi_card("Draft Orders", draft_count, icon="edit_note")
                kpi_card(
                    "Invoiced Revenue",
                    f"${invoiced_revenue:,.2f}",
                    icon="payments",
                    hint=f"Collected: ${collected_cash:,.2f}",
                )
                kpi_card(
                    "Synced Catalog",
                    len(items),
                    icon="sync",
                    hint=f"Customers: {len(customers)}",
                )

            with ui.tabs().classes("w-full") as tabs:
                orders_tab = ui.tab("Orders", icon="shopping_cart")
                won_tab = ui.tab(f"Won CRM Deals ({len(won_deals)})", icon="emoji_events")
                catalog_tab = ui.tab("Synced Master Data", icon="sync")

            with ui.tab_panels(tabs, value=orders_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(orders_tab).classes("p-0 pt-3 gap-3"):
                    if can_write:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button("New Sales Order", icon="add", on_click=order_dialog.open)

                    if not orders:
                        empty_state(
                            "shopping_cart",
                            "No sales orders yet",
                            "Create an order from synced Master Data, then invoice it.",
                        )
                    else:
                        order_rows = [
                            {
                                "id": str(o.id),
                                "order_number": o.order_number,
                                "customer": f"{o.customer_code} — {o.customer_name}",
                                "date": o.order_date.isoformat(),
                                "total": f"{o.currency} {o.total_amount:,.2f}",
                                "status": o.status,
                                "notes": o.notes or "-",
                            }
                            for o in orders
                        ]
                        data_table(
                            columns=[
                                {
                                    "name": "order_number",
                                    "label": "Order #",
                                    "field": "order_number",
                                    "align": "left",
                                },
                                {
                                    "name": "customer",
                                    "label": "Customer",
                                    "field": "customer",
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
                            rows=order_rows,
                        )

                        draft_orders = [o for o in orders if o.status == "draft"]
                        if can_invoice and draft_orders:
                            with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                                ui.label(
                                    "Invoice Draft Orders (posts to Accounting via Outbox)"
                                ).classes("text-sm font-semibold text-slate-700 mb-2")
                                for draft in draft_orders:

                                    async def _invoice(
                                        oid: uuid.UUID = draft.id,
                                        onum: str = draft.order_number,
                                    ) -> None:
                                        try:
                                            await service.invoice_order(
                                                tenant_id=user.tenant_id,
                                                order_id=oid,
                                                actor=user,
                                            )
                                        except (LookupError, ValueError) as exc:
                                            notify_error(str(exc))
                                            return
                                        notify_success(
                                            f"Invoiced {onum} & emitted sales.order.invoiced event."
                                        )
                                        ui.navigate.to("/sales")

                                    with ui.row().classes("items-center justify-between w-full"):
                                        ui.label(
                                            f"{draft.order_number} · {draft.customer_name} · "
                                            f"{draft.currency} {draft.total_amount:,.2f}"
                                        ).classes("text-sm text-slate-700")
                                        ui.button(
                                            "Confirm & Invoice",
                                            icon="receipt",
                                            on_click=_invoice,
                                            color="primary",
                                        ).props("dense")

                        invoiced_orders = [o for o in orders if o.status == "invoiced"]
                        if can_pay and invoiced_orders:
                            with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                                ui.label(
                                    "Receive Customer Payments (DR Cash / CR AR via Outbox)"
                                ).classes("text-sm font-semibold text-slate-700 mb-2")
                                for inv_order in invoiced_orders:

                                    async def _receive_payment(
                                        oid: uuid.UUID = inv_order.id,
                                        onum: str = inv_order.order_number,
                                    ) -> None:
                                        try:
                                            await service.mark_order_paid(
                                                tenant_id=user.tenant_id,
                                                order_id=oid,
                                                actor=user,
                                            )
                                        except (LookupError, ValueError) as exc:
                                            notify_error(str(exc))
                                            return
                                        notify_success(f"Payment received for {onum}.")
                                        ui.navigate.to("/sales")

                                    with ui.row().classes("items-center justify-between w-full"):
                                        ui.label(
                                            f"{inv_order.order_number} · "
                                            f"{inv_order.customer_name} · "
                                            f"{inv_order.currency} {inv_order.total_amount:,.2f}"
                                        ).classes("text-sm text-slate-700")
                                        ui.button(
                                            "Receive Payment",
                                            icon="payments",
                                            on_click=_receive_payment,
                                            color="positive",
                                        ).props("dense")

                with ui.tab_panel(won_tab).classes("p-0 pt-3 gap-3"):
                    if not won_deals:
                        empty_state(
                            "emoji_events",
                            "No won CRM deals yet",
                            "Mark a lead Won in CRM to queue it here automatically.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "lead_number",
                                    "label": "Lead #",
                                    "field": "lead_number",
                                    "align": "left",
                                },
                                {
                                    "name": "company_name",
                                    "label": "Company",
                                    "field": "company_name",
                                    "align": "left",
                                },
                                {
                                    "name": "contact_name",
                                    "label": "Contact",
                                    "field": "contact_name",
                                    "align": "left",
                                },
                                {
                                    "name": "expected_value",
                                    "label": "Value",
                                    "field": "expected_value",
                                    "align": "right",
                                },
                                {
                                    "name": "partner_code",
                                    "label": "Customer",
                                    "field": "partner_code",
                                    "align": "left",
                                },
                                {
                                    "name": "synced_at",
                                    "label": "Synced At",
                                    "field": "synced_at",
                                    "align": "left",
                                },
                            ],
                            rows=won_deals,
                        )

                with ui.tab_panel(catalog_tab).classes("p-0 pt-3 gap-4"):
                    ui.label("Synced Customers from master_data (MongoDB)").classes(
                        "text-sm font-semibold text-slate-700"
                    )
                    if not customers:
                        empty_state(
                            "groups",
                            "No synced customers yet",
                            "Create a customer (or 'both') partner in Master Data.",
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
                                    "id": str(c.partner_id),
                                    "code": c.code,
                                    "name": c.name,
                                    "type": c.partner_type,
                                    "synced": c.synced_at.isoformat(timespec="seconds"),
                                }
                                for c in customers
                            ],
                        )

                    ui.label("Synced Catalog Items from master_data (MongoDB)").classes(
                        "text-sm font-semibold text-slate-700 mt-4"
                    )
                    if not items:
                        empty_state(
                            "inventory_2",
                            "No synced items yet",
                            "Create an item in Master Data to sell it here.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "sku", "label": "SKU", "field": "sku", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "price",
                                    "label": "Base Price",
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
