"""NiceGUI views for the expenses module (lifecycle, categories, receipts, vendors)."""

from __future__ import annotations

import json
import uuid
from datetime import date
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
from modules.expenses.schemas import (
    CategoryCreate,
    ExpenseCreate,
    ExpensePayInput,
    ExpenseRejectInput,
)
from modules.expenses.services import ExpensesService


def _parse_tags(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()]


def _parse_breakdown(raw: str) -> list[dict[str, Any]]:
    text = raw.strip()
    if not text:
        return []
    parsed = json.loads(text)
    if not isinstance(parsed, list):
        raise ValueError("Itemized breakdown must be a JSON array.")
    return parsed


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for expenses."""

    @ui.page("/expenses")
    async def expenses_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("expenses")
        if not can_access_module(
            user.permissions,
            "expenses",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to expenses").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = ExpensesService(get_postgres_manager())
        categories = await service.list_categories(user.tenant_id)
        expenses = await service.list_expenses(user.tenant_id)
        vendors = await service.list_vendor_options(user.tenant_id)
        summary = await service.get_summary(user.tenant_id)

        can_write = has_permission(
            user.permissions, "expenses:expense:write", is_superuser=user.is_superuser
        )
        can_approve = has_permission(
            user.permissions, "expenses:expense:approve", is_superuser=user.is_superuser
        )
        can_pay = has_permission(
            user.permissions, "expenses:expense:pay", is_superuser=user.is_superuser
        )
        can_cat = has_permission(
            user.permissions, "expenses:category:write", is_superuser=user.is_superuser
        )

        cat_opts = {str(c.id): f"{c.code} — {c.name} (GL {c.gl_account_code})" for c in categories}
        vendor_by_id = {str(v.partner_id): v for v in vendors}
        vendor_opts = {"": "— None / Miscellaneous —"} | {
            str(v.partner_id): f"{v.code} — {v.name}" for v in vendors
        }

        # Dialog: Create Category
        with ui.dialog() as cat_dialog, ui.card().classes("w-full max-w-md p-6"):
            ui.label("Create Expense Category").classes("text-lg font-semibold mb-2")
            ccode_in = ui.input("Code *").props("outlined dense").classes("w-full")
            cname_in = ui.input("Name *").props("outlined dense").classes("w-full")
            cgl_in = (
                ui.input("GL Account Code", value="5000").props("outlined dense").classes("w-full")
            )

            async def _save_category() -> None:
                try:
                    payload = CategoryCreate(
                        code=ccode_in.value or "",
                        name=cname_in.value or "",
                        gl_account_code=cgl_in.value or "5000",
                    )
                    await service.create_category(tenant_id=user.tenant_id, data=payload)
                except (ValidationError, ValueError) as exc:
                    notify_error(str(exc))
                    return
                except IntegrityError:
                    notify_error("A category with that code already exists.")
                    return
                notify_success(f"Created category {payload.code}.")
                cat_dialog.close()
                ui.navigate.to("/expenses")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=cat_dialog.close).props("flat")
                ui.button("Save Category", on_click=_save_category, color="primary")

        # Dialog: Create Expense
        with ui.dialog() as exp_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Record Expense").classes("text-lg font-semibold mb-2")
            enum_in = (
                ui.input("Expense # *", value=f"EXP-{len(expenses) + 1:04d}")
                .props("outlined dense")
                .classes("w-full")
            )
            cat_in = (
                ui.select(cat_opts, value=next(iter(cat_opts), None), label="Category *")
                .props("outlined dense")
                .classes("w-full")
            )
            vendor_in = (
                ui.select(vendor_opts, value="", label="Vendor (synced from Master Data)")
                .props("outlined dense")
                .classes("w-full")
            )
            desc_in = ui.input("Description *").props("outlined dense").classes("w-full")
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
            method_in = (
                ui.select(
                    ["bank_transfer", "corporate_card", "cash", "reimbursement"],
                    value="bank_transfer",
                    label="Payment Method",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            with ui.row().classes("w-full gap-2"):
                rec_ref_in = ui.input("Receipt Ref #").props("outlined dense").classes("flex-1")
                rec_file_in = ui.input("Receipt File").props("outlined dense").classes("flex-1")
            tags_in = ui.input("Tags (comma-separated)").props("outlined dense").classes("w-full")
            notes_in = (
                ui.textarea("Notes (MongoDB)").props("outlined dense rows=2").classes("w-full")
            )
            breakdown_in = (
                ui.textarea("Itemized Breakdown (JSON list)", value="[]")
                .props("outlined dense rows=2")
                .classes("w-full font-mono text-xs")
            )

            async def _save_expense() -> None:
                if not cat_in.value:
                    notify_error("Seed or create an expense category first.")
                    return
                selected_vendor = vendor_by_id.get(vendor_in.value or "")
                try:
                    payload = ExpenseCreate(
                        expense_number=enum_in.value or "",
                        category_id=uuid.UUID(cat_in.value),
                        description=desc_in.value or "",
                        expense_date=date.today(),
                        amount=Decimal(str(amt_in.value or 0)).quantize(Decimal("0.01")),
                        tax_amount=Decimal(str(tax_in.value or 0)).quantize(Decimal("0.01")),
                        currency=curr_in.value or "USD",
                        payment_method=method_in.value or "bank_transfer",
                        vendor_id=selected_vendor.partner_id if selected_vendor else None,
                        vendor_code=selected_vendor.code if selected_vendor else None,
                        vendor_name=selected_vendor.name if selected_vendor else None,
                        receipt_reference=(rec_ref_in.value or "").strip(),
                        receipt_filename=(rec_file_in.value or "").strip(),
                        notes=(notes_in.value or "").strip(),
                        tags=_parse_tags(tags_in.value or ""),
                        line_breakdown=_parse_breakdown(breakdown_in.value or "[]"),
                    )
                    await service.create_expense(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError, LookupError, json.JSONDecodeError) as exc:
                    notify_error(str(exc))
                    return
                except IntegrityError:
                    notify_error("An expense with that number already exists.")
                    return
                notify_success(f"Created draft expense {payload.expense_number}.")
                exp_dialog.close()
                ui.navigate.to("/expenses")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=exp_dialog.close).props("flat")
                ui.button("Save Draft Expense", on_click=_save_expense, color="primary")

        # Dialog: Reject reason
        reject_dialog = ui.dialog()
        reject_target: dict[str, uuid.UUID | None] = {"id": None, "num": None}
        with reject_dialog, ui.card().classes("w-full max-w-md p-6"):
            ui.label("Reject Expense").classes("text-lg font-semibold mb-2")
            reason_in = ui.textarea("Reason *").props("outlined dense rows=2").classes("w-full")

            async def _confirm_reject() -> None:
                eid = reject_target["id"]
                if eid is None:
                    return
                try:
                    await service.reject_expense(
                        tenant_id=user.tenant_id,
                        expense_id=eid,
                        data=ExpenseRejectInput(reason=reason_in.value or ""),
                        actor=user,
                    )
                except (ValidationError, ValueError, LookupError) as exc:
                    notify_error(str(exc))
                    return
                notify_success("Expense rejected.")
                reject_dialog.close()
                ui.navigate.to("/expenses")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=reject_dialog.close).props("flat")
                ui.button("Confirm Reject", on_click=_confirm_reject, color="negative")

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Expenses",
            active_route="/expenses",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Expenses", summary.total_count, icon="receipt")
                kpi_card("Pending Approval", f"${summary.submitted_total:,.2f}", icon="pending")
                kpi_card(
                    "Approved (Unpaid AP)",
                    f"${summary.approved_total:,.2f}",
                    icon="account_balance_wallet",
                )
                kpi_card("Paid Spend", f"${summary.paid_total:,.2f}", icon="payments")

            with ui.tabs().classes("w-full") as tabs:
                exp_tab = ui.tab("Expenses", icon="receipt")
                cat_tab = ui.tab("Categories", icon="category")
                breakdown_tab = ui.tab("Spend Breakdown", icon="pie_chart")
                vendors_tab = ui.tab("Synced Vendors", icon="sync")

            with ui.tab_panels(tabs, value=exp_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(exp_tab).classes("p-0 pt-3 gap-3"):
                    if can_write:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button("New Expense", icon="add", on_click=exp_dialog.open)

                    if not expenses:
                        empty_state(
                            "receipt",
                            "No expenses recorded yet",
                            "Seed categories, record an expense, approve (AP), then mark paid.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "number",
                                    "label": "Expense #",
                                    "field": "number",
                                    "align": "left",
                                },
                                {
                                    "name": "category",
                                    "label": "Category",
                                    "field": "category",
                                    "align": "left",
                                },
                                {
                                    "name": "vendor",
                                    "label": "Vendor",
                                    "field": "vendor",
                                    "align": "left",
                                },
                                {
                                    "name": "description",
                                    "label": "Description",
                                    "field": "description",
                                    "align": "left",
                                },
                                {
                                    "name": "total",
                                    "label": "Total",
                                    "field": "total",
                                    "align": "right",
                                },
                                {
                                    "name": "receipt",
                                    "label": "Receipt",
                                    "field": "receipt",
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
                                    "id": str(e.id),
                                    "number": e.expense_number,
                                    "category": e.category_code,
                                    "vendor": e.vendor_code or "-",
                                    "description": e.description,
                                    "total": f"{e.currency} {e.total_amount:,.2f}",
                                    "receipt": e.receipt_reference or "-",
                                    "status": e.status,
                                }
                                for e in expenses
                            ],
                        )

                        actionable = [
                            e
                            for e in expenses
                            if e.status in ("draft", "submitted", "approved", "rejected")
                        ]
                        if actionable:
                            with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                                ui.label("Workflow Actions (Accounting syncs via Outbox)").classes(
                                    "text-sm font-semibold text-slate-700 mb-2"
                                )
                                for exp in actionable:
                                    with ui.row().classes(
                                        "items-center justify-between w-full flex-wrap gap-2 py-1"
                                    ):
                                        ui.label(
                                            f"{exp.expense_number} · {exp.description} · "
                                            f"{exp.currency} {exp.total_amount:,.2f} [{exp.status}]"
                                        ).classes("text-sm text-slate-700")
                                        with ui.row().classes("gap-1"):
                                            if can_write and exp.status in ("draft", "rejected"):

                                                async def _submit(eid: uuid.UUID = exp.id) -> None:
                                                    await service.submit_expense(
                                                        tenant_id=user.tenant_id,
                                                        expense_id=eid,
                                                        actor=user,
                                                    )
                                                    notify_success("Expense submitted.")
                                                    ui.navigate.to("/expenses")

                                                ui.button("Submit", on_click=_submit).props(
                                                    "outline dense"
                                                )
                                            if can_approve and exp.status == "submitted":

                                                async def _approve(eid: uuid.UUID = exp.id) -> None:
                                                    await service.approve_expense(
                                                        tenant_id=user.tenant_id,
                                                        expense_id=eid,
                                                        actor=user,
                                                    )
                                                    notify_success(
                                                        "Approved & emitted expense.approved."
                                                    )
                                                    ui.navigate.to("/expenses")

                                                def _open_reject(eid: uuid.UUID = exp.id) -> None:
                                                    reject_target["id"] = eid
                                                    reason_in.value = ""
                                                    reject_dialog.open()

                                                ui.button(
                                                    "Approve", on_click=_approve, color="positive"
                                                ).props("dense")
                                                ui.button(
                                                    "Reject",
                                                    on_click=_open_reject,
                                                    color="negative",
                                                ).props("outline dense")
                                            if can_pay and exp.status == "approved":

                                                async def _pay(eid: uuid.UUID = exp.id) -> None:
                                                    await service.pay_expense(
                                                        tenant_id=user.tenant_id,
                                                        expense_id=eid,
                                                        data=ExpensePayInput(),
                                                        actor=user,
                                                    )
                                                    notify_success(
                                                        "Marked paid & emitted expense.paid."
                                                    )
                                                    ui.navigate.to("/expenses")

                                                ui.button(
                                                    "Mark Paid",
                                                    icon="payments",
                                                    on_click=_pay,
                                                    color="primary",
                                                ).props("dense")

                with ui.tab_panel(cat_tab).classes("p-0 pt-3 gap-3"):
                    if can_cat:
                        with ui.row().classes("justify-end w-full gap-2 mb-2"):

                            async def _seed_cats() -> None:
                                created = await service.ensure_default_categories(user.tenant_id)
                                notify_success(f"Seeded {created} default category(ies).")
                                ui.navigate.to("/expenses")

                            ui.button(
                                "Seed Default Categories",
                                icon="auto_fix_high",
                                on_click=_seed_cats,
                            ).props("outline")
                            ui.button("New Category", icon="add", on_click=cat_dialog.open)

                    if not categories:
                        empty_state(
                            "category",
                            "No expense categories yet",
                            "Click 'Seed Default Categories' to add standard categories.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "code", "label": "Code", "field": "code", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {
                                    "name": "gl",
                                    "label": "GL Account",
                                    "field": "gl",
                                    "align": "left",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(c.id),
                                    "code": c.code,
                                    "name": c.name,
                                    "gl": c.gl_account_code,
                                }
                                for c in categories
                            ],
                        )

                with ui.tab_panel(breakdown_tab).classes("p-0 pt-3 gap-3"):
                    if not summary.by_category:
                        empty_state(
                            "pie_chart",
                            "No spend data yet",
                            "Non-rejected expenses roll up by category here.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "code",
                                    "label": "Category",
                                    "field": "code",
                                    "align": "left",
                                },
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {"name": "gl", "label": "GL Code", "field": "gl", "align": "left"},
                                {
                                    "name": "count",
                                    "label": "Count",
                                    "field": "count",
                                    "align": "right",
                                },
                                {
                                    "name": "total",
                                    "label": "Total Spend",
                                    "field": "total",
                                    "align": "right",
                                },
                            ],
                            rows=[
                                {
                                    "id": c.category_code,
                                    "code": c.category_code,
                                    "name": c.category_name,
                                    "gl": c.gl_account_code,
                                    "count": c.expense_count,
                                    "total": f"${c.total_amount:,.2f}",
                                }
                                for c in summary.by_category
                            ],
                        )

                with ui.tab_panel(vendors_tab).classes("p-0 pt-3 gap-3"):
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
