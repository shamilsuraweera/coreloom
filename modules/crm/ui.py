"""NiceGUI views for the crm module (pipeline, MongoDB timelines, synced revenue)."""

from __future__ import annotations

import uuid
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
    status_badge,
)
from core.ui.shell import CoreContext, get_current_ui_user, get_tenant_name, render_shell
from modules.crm.schemas import ActivityCreate, LeadCreate, LeadStage, LeadStageUpdate
from modules.crm.services import CrmService

_NEXT_STAGES: tuple[tuple[str, LeadStage, str], ...] = (
    ("Qualify", "qualified", "indigo"),
    ("Proposal", "proposal", "cyan"),
    ("Won", "won", "positive"),
    ("Lost", "lost", "negative"),
)


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for crm."""

    @ui.page("/crm")
    async def crm_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("crm")
        if not can_access_module(
            user.permissions,
            "crm",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to crm").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = CrmService(get_postgres_manager())
        leads = await service.list_leads(user.tenant_id)
        partners = await service.list_partner_projections(user.tenant_id)
        orders = await service.list_order_projections(user.tenant_id)

        can_write = has_permission(
            user.permissions, "crm:lead:write", is_superuser=user.is_superuser
        )
        can_activity = has_permission(
            user.permissions, "crm:activity:write", is_superuser=user.is_superuser
        )

        partner_by_id = {str(p.partner_id): p for p in partners}
        partner_opts = {"": "— None (unlinked prospect) —"} | {
            str(p.partner_id): f"{p.code} — {p.name}" for p in partners
        }

        # Dialog: Create Lead
        with ui.dialog() as lead_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Create CRM Lead").classes("text-lg font-semibold mb-2")
            lnum_in = (
                ui.input("Lead Number *", value=f"LEAD-{len(leads) + 1:04d}")
                .props("outlined dense")
                .classes("w-full")
            )
            company_in = ui.input("Company Name *").props("outlined dense").classes("w-full")
            contact_in = ui.input("Contact Name *").props("outlined dense").classes("w-full")
            with ui.row().classes("w-full gap-2"):
                email_in = ui.input("Email").props("outlined dense").classes("flex-1")
                phone_in = ui.input("Phone").props("outlined dense").classes("flex-1")
            with ui.row().classes("w-full gap-2"):
                source_in = (
                    ui.select(
                        ["website", "referral", "outbound", "event", "other"],
                        value="website",
                        label="Source",
                    )
                    .props("outlined dense")
                    .classes("flex-1")
                )
                val_in = (
                    ui.number("Expected Value", value=0.0, min=0.0, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
            partner_in = (
                ui.select(partner_opts, value="", label="Link Synced Customer (optional)")
                .props("outlined dense")
                .classes("w-full")
            )
            note_in = (
                ui.textarea("Initial Note (MongoDB Timeline)")
                .props("outlined dense rows=2")
                .classes("w-full")
            )

            async def _save_lead() -> None:
                selected_partner = partner_by_id.get(partner_in.value or "")
                try:
                    payload = LeadCreate(
                        lead_number=lnum_in.value or "",
                        company_name=company_in.value or "",
                        contact_name=contact_in.value or "",
                        email=(email_in.value or "").strip() or None,
                        phone=(phone_in.value or "").strip() or None,
                        source=source_in.value or "website",
                        expected_value=Decimal(str(val_in.value or 0)).quantize(Decimal("0.01")),
                        partner_id=selected_partner.partner_id if selected_partner else None,
                        partner_code=selected_partner.code if selected_partner else None,
                        initial_note=(note_in.value or "").strip(),
                    )
                    await service.create_lead(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError) as exc:
                    notify_error(f"Invalid lead: {exc}")
                    return
                except IntegrityError:
                    notify_error("A lead with that number already exists.")
                    return
                notify_success(f"Created lead {payload.lead_number}.")
                lead_dialog.close()
                ui.navigate.to("/crm")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=lead_dialog.close).props("flat")
                ui.button("Save Lead", on_click=_save_lead, color="primary")

        # Dialog: Activity Timeline
        timeline_dialog = ui.dialog()
        with timeline_dialog, ui.card().classes("w-full max-w-xl p-6"):
            timeline_title = ui.label("Activity Timeline").classes("text-lg font-semibold")
            timeline_list = ui.column().classes("w-full gap-2 max-h-72 overflow-y-auto my-2")
            act_type = (
                ui.select(["note", "call", "email", "meeting"], value="note", label="Activity")
                .props("outlined dense")
                .classes("w-full")
            )
            act_summary = ui.textarea("Summary").props("outlined dense rows=2").classes("w-full")
            active_lead: dict[str, uuid.UUID | None] = {"id": None}

            async def _refresh_timeline(lead_id: uuid.UUID, label: str) -> None:
                active_lead["id"] = lead_id
                timeline_title.text = f"Timeline — {label}"
                entries = await service.get_timeline(user.tenant_id, lead_id)
                timeline_list.clear()
                with timeline_list:
                    if not entries:
                        ui.label("No activities yet.").classes("text-sm text-slate-400")
                    for entry in entries:
                        with ui.card().classes("w-full p-3 bg-slate-50 border border-slate-200"):
                            with ui.row().classes("items-center justify-between w-full"):
                                status_badge(entry.activity_type, color="indigo-2").classes(
                                    "text-indigo-900"
                                )
                                ui.label(entry.occurred_at.isoformat(timespec="seconds")).classes(
                                    "text-xs text-slate-400"
                                )
                            ui.label(entry.summary).classes("text-sm text-slate-800 mt-1")
                            if entry.actor_email:
                                ui.label(entry.actor_email).classes("text-xs text-slate-400")

            async def _log_activity() -> None:
                lead_id = active_lead["id"]
                if lead_id is None:
                    return
                try:
                    kind = cast(
                        Literal["note", "call", "email", "meeting"],
                        act_type.value or "note",
                    )
                    await service.add_activity(
                        tenant_id=user.tenant_id,
                        lead_id=lead_id,
                        data=ActivityCreate(
                            activity_type=kind,
                            summary=act_summary.value or "",
                        ),
                        actor=user,
                    )
                except (ValidationError, ValueError, LookupError) as exc:
                    notify_error(str(exc))
                    return
                act_summary.value = ""
                notify_success("Activity logged to MongoDB timeline.")
                await _refresh_timeline(lead_id, timeline_title.text.removeprefix("Timeline — "))

            with ui.row().classes("justify-end w-full gap-2 mt-2"):
                ui.button("Close", on_click=timeline_dialog.close).props("flat")
                if can_activity:
                    ui.button("Log Activity", icon="add_comment", on_click=_log_activity)

        open_value = sum(
            (
                lead.expected_value
                for lead in leads
                if lead.stage in ("new", "qualified", "proposal")
            ),
            Decimal("0.00"),
        )
        won_value = sum(
            (lead.expected_value for lead in leads if lead.stage == "won"),
            Decimal("0.00"),
        )

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="CRM",
            active_route="/crm",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Total Leads", len(leads), icon="support_agent")
                kpi_card("Open Pipeline", f"${open_value:,.2f}", icon="trending_up")
                kpi_card("Won Pipeline", f"${won_value:,.2f}", icon="emoji_events")
                kpi_card(
                    "Invoiced Orders",
                    len(orders),
                    icon="sync",
                    hint=f"Customers: {len(partners)}",
                )

            with ui.tabs().classes("w-full") as tabs:
                pipeline_tab = ui.tab("Pipeline & Leads", icon="view_kanban")
                synced_tab = ui.tab("Synced Customers & Revenue", icon="sync")

            with ui.tab_panels(tabs, value=pipeline_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(pipeline_tab).classes("p-0 pt-3 gap-3"):
                    if can_write:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button("New Lead", icon="person_add", on_click=lead_dialog.open)

                    if not leads:
                        empty_state(
                            "support_agent",
                            "No leads in pipeline yet",
                            "Create a lead to track stages, log timelines, and emit crm.lead.won.",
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
                                    "name": "company",
                                    "label": "Company",
                                    "field": "company",
                                    "align": "left",
                                },
                                {
                                    "name": "contact",
                                    "label": "Contact",
                                    "field": "contact",
                                    "align": "left",
                                },
                                {
                                    "name": "stage",
                                    "label": "Stage",
                                    "field": "stage",
                                    "align": "left",
                                },
                                {
                                    "name": "value",
                                    "label": "Expected",
                                    "field": "value",
                                    "align": "right",
                                },
                                {
                                    "name": "partner",
                                    "label": "Customer",
                                    "field": "partner",
                                    "align": "left",
                                },
                                {
                                    "name": "activities",
                                    "label": "Timeline",
                                    "field": "activities",
                                    "align": "right",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(lead.id),
                                    "lead_number": lead.lead_number,
                                    "company": lead.company_name,
                                    "contact": lead.contact_name,
                                    "stage": lead.stage,
                                    "value": f"{lead.currency} {lead.expected_value:,.2f}",
                                    "partner": lead.partner_code or "-",
                                    "activities": lead.activity_count,
                                }
                                for lead in leads
                            ],
                        )

                        with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                            ui.label("Lead Actions & Activity Timelines").classes(
                                "text-sm font-semibold text-slate-700 mb-2"
                            )
                            for lead in leads:

                                async def _open_tl(
                                    lid: uuid.UUID = lead.id,
                                    lbl: str = f"{lead.lead_number} — {lead.company_name}",
                                ) -> None:
                                    await _refresh_timeline(lid, lbl)
                                    timeline_dialog.open()

                                with ui.row().classes(
                                    "items-center justify-between w-full flex-wrap gap-2 py-1"
                                ):
                                    ui.label(
                                        f"{lead.lead_number} · {lead.company_name} [{lead.stage}]"
                                    ).classes("text-sm text-slate-700")
                                    with ui.row().classes("gap-1"):
                                        ui.button(
                                            f"Timeline ({lead.activity_count})",
                                            icon="forum",
                                            on_click=_open_tl,
                                        ).props("flat dense")
                                        if can_write:
                                            for btn_label, target_stage, color in _NEXT_STAGES:
                                                if lead.stage == target_stage:
                                                    continue

                                                async def _move(
                                                    lid: uuid.UUID = lead.id,
                                                    stg: LeadStage = target_stage,
                                                    lnum: str = lead.lead_number,
                                                ) -> None:
                                                    await service.update_stage(
                                                        tenant_id=user.tenant_id,
                                                        lead_id=lid,
                                                        data=LeadStageUpdate(stage=stg),
                                                        actor=user,
                                                    )
                                                    notify_success(f"{lnum} moved to {stg}.")
                                                    ui.navigate.to("/crm")

                                                ui.button(
                                                    btn_label,
                                                    on_click=_move,
                                                    color=color,
                                                ).props("outline dense")

                with ui.tab_panel(synced_tab).classes("p-0 pt-3 gap-4"):
                    ui.label("Synced Customers from master_data (MongoDB)").classes(
                        "text-sm font-semibold text-slate-700"
                    )
                    if not partners:
                        empty_state(
                            "groups",
                            "No synced customers yet",
                            "Create a customer partner in Master Data to link it to CRM leads.",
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
                                    "id": str(p.partner_id),
                                    "code": p.code,
                                    "name": p.name,
                                    "type": p.partner_type,
                                    "synced": p.synced_at.isoformat(timespec="seconds"),
                                }
                                for p in partners
                            ],
                        )

                    ui.label("Invoiced Orders Synced from sales (MongoDB)").classes(
                        "text-sm font-semibold text-slate-700 mt-4"
                    )
                    if not orders:
                        empty_state(
                            "receipt_long",
                            "No invoiced orders synced yet",
                            "Invoice a sales order to record revenue and update linked timelines.",
                        )
                    else:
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
                                {
                                    "name": "total",
                                    "label": "Total",
                                    "field": "total",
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
                                    "id": str(o.order_id),
                                    "order_number": o.order_number,
                                    "customer": f"{o.customer_code} — {o.customer_name}",
                                    "total": f"{o.currency} {o.total_amount}",
                                    "synced": o.synced_at.isoformat(timespec="seconds"),
                                }
                                for o in orders
                            ],
                        )
