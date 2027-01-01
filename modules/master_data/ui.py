"""NiceGUI views for the master_data module."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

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
from modules.master_data.schemas import ItemCreate, PartnerCreate
from modules.master_data.services import MasterDataService


def _parse_json_attrs(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if not text:
        return {}
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError('Dynamic attributes must be a JSON object (e.g. {"color": "blue"}).')
    return parsed


def _parse_tags(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()]


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for master_data."""

    @ui.page("/master-data")
    async def master_data_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("master_data")
        if not can_access_module(
            user.permissions,
            "master_data",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to master_data").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = MasterDataService(get_postgres_manager())
        items = await service.list_items(user.tenant_id)
        partners = await service.list_partners(user.tenant_id)
        can_write_item = has_permission(
            user.permissions, "master_data:item:write", is_superuser=user.is_superuser
        )
        can_write_partner = has_permission(
            user.permissions, "master_data:partner:write", is_superuser=user.is_superuser
        )

        # Dialog: New Item
        with ui.dialog() as item_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Create Catalog Item").classes("text-lg font-semibold mb-2")
            sku_in = ui.input("SKU *").props("outlined dense").classes("w-full")
            name_in = ui.input("Name *").props("outlined dense").classes("w-full")
            with ui.row().classes("w-full gap-2"):
                type_in = (
                    ui.select(["product", "service"], value="product", label="Type")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                uom_in = ui.input("UOM", value="unit").props("outlined dense").classes("flex-1")
            with ui.row().classes("w-full gap-2"):
                price_in = (
                    ui.number("Base Price", value=0.0, min=0, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                curr_in = ui.input("Currency", value="USD").props("outlined dense").classes("w-28")
            tags_in = ui.input("Tags (comma-separated)").props("outlined dense").classes("w-full")
            attrs_in = (
                ui.textarea("Dynamic Attributes (MongoDB JSON)", value="{}")
                .props("outlined dense rows=3")
                .classes("w-full font-mono text-xs")
            )

            async def _save_item() -> None:
                try:
                    payload = ItemCreate(
                        sku=sku_in.value or "",
                        name=name_in.value or "",
                        item_type=type_in.value or "product",
                        unit_of_measure=uom_in.value or "unit",
                        base_price=Decimal(str(price_in.value or 0)),
                        currency=curr_in.value or "USD",
                        tags=_parse_tags(tags_in.value or ""),
                        attributes=_parse_json_attrs(attrs_in.value or "{}"),
                    )
                    await service.create_item(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                    notify_error(f"Invalid item data: {exc}")
                    return
                except IntegrityError:
                    notify_error("An item with that SKU already exists.")
                    return
                notify_success(f"Created item {payload.sku} & emitted outbox event.")
                item_dialog.close()
                ui.navigate.to("/master-data")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=item_dialog.close).props("flat")
                ui.button("Save Item", on_click=_save_item, color="primary")

        # Dialog: New Partner
        with ui.dialog() as partner_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Create Business Partner").classes("text-lg font-semibold mb-2")
            pcode_in = ui.input("Code *").props("outlined dense").classes("w-full")
            pname_in = ui.input("Name *").props("outlined dense").classes("w-full")
            with ui.row().classes("w-full gap-2"):
                ptype_in = (
                    ui.select(["customer", "vendor", "both"], value="customer", label="Type")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                ptax_in = ui.input("Tax ID").props("outlined dense").classes("flex-1")
            pemail_in = ui.input("Email").props("outlined dense").classes("w-full")
            ptags_in = ui.input("Tags (comma-separated)").props("outlined dense").classes("w-full")
            pattrs_in = (
                ui.textarea("Dynamic Profile Attributes (MongoDB JSON)", value="{}")
                .props("outlined dense rows=3")
                .classes("w-full font-mono text-xs")
            )

            async def _save_partner() -> None:
                try:
                    payload = PartnerCreate(
                        code=pcode_in.value or "",
                        name=pname_in.value or "",
                        partner_type=ptype_in.value or "customer",
                        email=(pemail_in.value or "").strip() or None,
                        tax_id=(ptax_in.value or "").strip() or None,
                        tags=_parse_tags(ptags_in.value or ""),
                        attributes=_parse_json_attrs(pattrs_in.value or "{}"),
                    )
                    await service.create_partner(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                    notify_error(f"Invalid partner data: {exc}")
                    return
                except IntegrityError:
                    notify_error("A partner with that code already exists.")
                    return
                notify_success(f"Created partner {payload.code} & emitted outbox event.")
                partner_dialog.close()
                ui.navigate.to("/master-data")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=partner_dialog.close).props("flat")
                ui.button("Save Partner", on_click=_save_partner, color="primary")

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Master Data",
            active_route="/master-data",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Catalog Items", len(items), icon="inventory_2")
                kpi_card("Business Partners", len(partners), icon="groups")

            with ui.tabs().classes("w-full") as tabs:
                items_tab = ui.tab("Items", icon="inventory_2")
                partners_tab = ui.tab("Partners", icon="groups")

            with ui.tab_panels(tabs, value=items_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(items_tab).classes("p-0 pt-3 gap-3"):
                    if can_write_item:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button("New Item", icon="add", on_click=item_dialog.open)
                    if not items:
                        empty_state(
                            "inventory_2",
                            "No catalog items yet",
                            "Create an item to store Postgres + Mongo data and notify Accounting.",
                        )
                    else:
                        item_rows = [
                            {
                                "id": str(i.id),
                                "sku": i.sku,
                                "name": i.name,
                                "type": i.item_type,
                                "price": f"{i.currency} {i.base_price:.2f}",
                                "tags": ", ".join(i.tags),
                                "attrs": json.dumps(i.attributes) if i.attributes else "{}",
                            }
                            for i in items
                        ]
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
                                {"name": "tags", "label": "Tags", "field": "tags", "align": "left"},
                                {
                                    "name": "attrs",
                                    "label": "Mongo Attrs",
                                    "field": "attrs",
                                    "align": "left",
                                },
                            ],
                            rows=item_rows,
                        )

                with ui.tab_panel(partners_tab).classes("p-0 pt-3 gap-3"):
                    if can_write_partner:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button(
                                "New Partner", icon="person_add", on_click=partner_dialog.open
                            )
                    if not partners:
                        empty_state(
                            "groups",
                            "No partners yet",
                            "Create a customer or vendor to emit events synced into Accounting.",
                        )
                    else:
                        partner_rows = [
                            {
                                "id": str(p.id),
                                "code": p.code,
                                "name": p.name,
                                "type": p.partner_type,
                                "email": p.email or "-",
                                "tags": ", ".join(p.tags),
                                "attrs": json.dumps(p.attributes) if p.attributes else "{}",
                            }
                            for p in partners
                        ]
                        data_table(
                            columns=[
                                {"name": "code", "label": "Code", "field": "code", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "email",
                                    "label": "Email",
                                    "field": "email",
                                    "align": "left",
                                },
                                {"name": "tags", "label": "Tags", "field": "tags", "align": "left"},
                                {
                                    "name": "attrs",
                                    "label": "Mongo Attrs",
                                    "field": "attrs",
                                    "align": "left",
                                },
                            ],
                            rows=partner_rows,
                        )
