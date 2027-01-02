"""NiceGUI views for credit_bills (vendor credit bills & customer credit notes)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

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
from modules.credit_bills.schemas import CreditBillCreate
from modules.credit_bills.services import CreditBillsService


def _parse_tags(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()]


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for credit_bills."""

    @ui.page("/credit-bills")
    async def credit_bills_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("credit_bills")
        if not can_access_module(
            user.permissions,
            "credit_bills",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to credit_bills").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = CreditBillsService(get_postgres_manager())
        bills = await service.list_bills(user.tenant_id)
        partners = await service.list_partners(user.tenant_id)
        sources = await service.list_source_docs(user.tenant_id)

        can_write = has_permission(
            user.permissions, "credit_bills:bill:write", is_superuser=user.is_superuser
        )
        can_issue = has_permission(
            user.permissions, "credit_bills:bill:issue", is_superuser=user.is_superuser
        )
        can_refund = has_permission(
            user.permissions, "credit_bills:bill:refund", is_superuser=user.is_superuser
        )

        partner_by_id = {str(p.partner_id): p for p in partners}
        partner_opts = {"": "— None —"} | {
            str(p.partner_id): f"{p.code} — {p.name} ({p.partner_type})" for p in partners
        }
        source_opts = {"": "— Unlinked —"} | {
            s.doc_number: f"{s.doc_number} ({s.source_type}, {s.currency} {s.total_amount})"
            for s in sources
        }

        with ui.dialog() as bill_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Create Credit Bill / Credit Note").classes("text-lg font-semibold mb-2")
            cnum_in = (
                ui.input("Credit # *", value=f"CB-{len(bills) + 1:04d}")
                .props("outlined dense")
                .classes("w-full")
            )
            btype_in = (
                ui.select(
                    {
                        "vendor_credit": "Vendor Credit Bill (reduces AP)",
                        "customer_credit": "Customer Credit Note (reduces AR)",
                    },
                    value="vendor_credit",
                    label="Type *",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            partner_in = (
                ui.select(partner_opts, value="", label="Partner (synced from Master Data)")
                .props("outlined dense")
                .classes("w-full")
            )
            ref_in = (
                ui.select(source_opts, value="", label="Source Document (PO / SO / Expense)")
                .props("outlined dense")
                .classes("w-full")
            )
            reason_in = ui.input("Reason *").props("outlined dense").classes("w-full")
            with ui.row().classes("w-full gap-2"):
                amt_in = (
                    ui.number("Subtotal *", value=0.0, min=0.01, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                tax_in = (
                    ui.number("Tax", value=0.0, min=0.0, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                curr_in = ui.input("Curr", value="USD").props("outlined dense").classes("w-24")
            tags_in = ui.input("Tags (comma-separated)").props("outlined dense").classes("w-full")
            notes_in = (
                ui.textarea("Notes (MongoDB)").props("outlined dense rows=2").classes("w-full")
            )

            async def _save_bill() -> None:
                partner = partner_by_id.get(partner_in.value or "")
                try:
                    payload = CreditBillCreate(
                        credit_number=cnum_in.value or "",
                        bill_type=btype_in.value or "vendor_credit",
                        partner_id=partner.partner_id if partner else None,
                        partner_code=partner.code if partner else None,
                        partner_name=partner.name if partner else "",
                        reference_doc=(ref_in.value or "").strip() or None,
                        reason=reason_in.value or "",
                        bill_date=date.today(),
                        amount=Decimal(str(amt_in.value or 0)).quantize(Decimal("0.01")),
                        tax_amount=Decimal(str(tax_in.value or 0)).quantize(Decimal("0.01")),
                        currency=curr_in.value or "USD",
                        tags=_parse_tags(tags_in.value or ""),
                        notes=(notes_in.value or "").strip(),
                    )
                    await service.create_bill(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError) as exc:
                    notify_error(str(exc))
                    return
                except IntegrityError:
                    notify_error("A credit bill with that number already exists.")
                    return
                notify_success(f"Created draft credit bill {payload.credit_number}.")
                bill_dialog.close()
                ui.navigate.to("/credit-bills")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=bill_dialog.close).props("flat")
                ui.button("Save Draft", on_click=_save_bill, color="primary")

        vendor_total = sum(
            (
                b.total_amount
                for b in bills
                if b.bill_type == "vendor_credit" and b.status != "draft"
            ),
            Decimal("0.00"),
        )
        cust_total = sum(
            (
                b.total_amount
                for b in bills
                if b.bill_type == "customer_credit" and b.status != "draft"
            ),
            Decimal("0.00"),
        )
        refunded_total = sum(
            (b.total_amount for b in bills if b.status == "refunded"),
            Decimal("0.00"),
        )

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Credit Bills & Notes",
            active_route="/credit-bills",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Total Credit Bills", len(bills), icon="assignment_return")
                kpi_card("Vendor Credits (AP)", f"${vendor_total:,.2f}", icon="arrow_downward")
                kpi_card("Customer Credits (AR)", f"${cust_total:,.2f}", icon="arrow_upward")
                kpi_card("Cash Refunded", f"${refunded_total:,.2f}", icon="payments")

            with ui.tabs().classes("w-full") as tabs:
                bills_tab = ui.tab("Credit Bills", icon="assignment_return")
                sources_tab = ui.tab("Synced Source Docs", icon="sync")

            with ui.tab_panels(tabs, value=bills_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(bills_tab).classes("p-0 pt-3 gap-3"):
                    if can_write:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button("New Credit Bill", icon="add", on_click=bill_dialog.open)

                    if not bills:
                        empty_state(
                            "assignment_return",
                            "No credit bills or notes yet",
                            "Issue a vendor credit bill (AP) or customer credit note (AR).",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "number",
                                    "label": "Credit #",
                                    "field": "number",
                                    "align": "left",
                                },
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "partner",
                                    "label": "Partner",
                                    "field": "partner",
                                    "align": "left",
                                },
                                {
                                    "name": "ref",
                                    "label": "Ref Doc",
                                    "field": "ref",
                                    "align": "left",
                                },
                                {
                                    "name": "reason",
                                    "label": "Reason",
                                    "field": "reason",
                                    "align": "left",
                                },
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
                            ],
                            rows=[
                                {
                                    "id": str(b.id),
                                    "number": b.credit_number,
                                    "type": b.bill_type,
                                    "partner": b.partner_code or "-",
                                    "ref": b.reference_doc or "-",
                                    "reason": b.reason,
                                    "total": f"{b.currency} {b.total_amount:,.2f}",
                                    "status": b.status,
                                }
                                for b in bills
                            ],
                        )

                        actionable = [b for b in bills if b.status in ("draft", "issued")]
                        if actionable:
                            with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                                ui.label("Workflow Actions (Accounting syncs via Outbox)").classes(
                                    "text-sm font-semibold text-slate-700 mb-2"
                                )
                                for bill in actionable:
                                    with ui.row().classes(
                                        "items-center justify-between w-full flex-wrap gap-2 py-1"
                                    ):
                                        ui.label(
                                            f"{bill.credit_number} · {bill.bill_type} · "
                                            f"{bill.currency} {bill.total_amount:,.2f} "
                                            f"[{bill.status}]"
                                        ).classes("text-sm text-slate-700")
                                        with ui.row().classes("gap-1"):
                                            if can_issue and bill.status == "draft":

                                                async def _issue(bid: uuid.UUID = bill.id) -> None:
                                                    await service.issue_bill(
                                                        tenant_id=user.tenant_id,
                                                        bill_id=bid,
                                                        actor=user,
                                                    )
                                                    notify_success(
                                                        "Issued & emitted credit_bills.bill.issued."
                                                    )
                                                    ui.navigate.to("/credit-bills")

                                                ui.button(
                                                    "Issue Credit",
                                                    icon="check_circle",
                                                    on_click=_issue,
                                                    color="indigo",
                                                ).props("dense")
                                            if can_refund and bill.status == "issued":

                                                async def _refund(bid: uuid.UUID = bill.id) -> None:
                                                    await service.refund_bill(
                                                        tenant_id=user.tenant_id,
                                                        bill_id=bid,
                                                        actor=user,
                                                    )
                                                    notify_success(
                                                        "Refunded & emitted bill.refunded."
                                                    )
                                                    ui.navigate.to("/credit-bills")

                                                ui.button(
                                                    "Record Cash Refund",
                                                    icon="payments",
                                                    on_click=_refund,
                                                    color="primary",
                                                ).props("dense")

                with ui.tab_panel(sources_tab).classes("p-0 pt-3 gap-3"):
                    if not sources:
                        empty_state(
                            "sync",
                            "No synced source documents yet",
                            "Invoiced SOs, billed POs, and approved expenses appear here.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "type",
                                    "label": "Source",
                                    "field": "type",
                                    "align": "left",
                                },
                                {
                                    "name": "doc",
                                    "label": "Document #",
                                    "field": "doc",
                                    "align": "left",
                                },
                                {
                                    "name": "partner",
                                    "label": "Partner",
                                    "field": "partner",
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
                                    "id": s.doc_number,
                                    "type": s.source_type,
                                    "doc": s.doc_number,
                                    "partner": f"{s.partner_code} {s.partner_name}".strip() or "-",
                                    "total": f"{s.currency} {s.total_amount}",
                                    "synced": s.synced_at.isoformat(timespec="seconds"),
                                }
                                for s in sources
                            ],
                        )
