"""NiceGUI views for vendor_bills (unified AP bills ledger, aging, and partial payments)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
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
from modules.vendor_bills.schemas import VendorBillCreate, VendorBillPaymentInput
from modules.vendor_bills.services import VendorBillsService


def _parse_tags(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()]


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for vendor_bills."""

    @ui.page("/vendor-bills")
    async def vendor_bills_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("vendor_bills")
        if not can_access_module(
            user.permissions,
            "vendor_bills",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to vendor_bills").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = VendorBillsService(get_postgres_manager())
        bills = await service.list_bills(user.tenant_id)
        payments = await service.list_payments(user.tenant_id)
        vendors = await service.list_vendors(user.tenant_id)

        can_write = has_permission(
            user.permissions, "vendor_bills:bill:write", is_superuser=user.is_superuser
        )
        can_post = has_permission(
            user.permissions, "vendor_bills:bill:post", is_superuser=user.is_superuser
        )
        can_pay = has_permission(
            user.permissions, "vendor_bills:bill:pay", is_superuser=user.is_superuser
        )

        vendor_by_id = {str(v.partner_id): v for v in vendors}
        vendor_opts = {"": "— None —"} | {
            str(v.partner_id): f"{v.code} — {v.name}" for v in vendors
        }

        # Dialog: New Standalone Vendor Bill
        with ui.dialog() as bill_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Create Standalone Vendor Bill").classes("text-lg font-semibold mb-2")
            bnum_in = (
                ui.input("Bill # *", value=f"VB-{len(bills) + 1:04d}")
                .props("outlined dense")
                .classes("w-full")
            )
            invref_in = ui.input("Vendor Invoice #").props("outlined dense").classes("w-full")
            vendor_in = (
                ui.select(vendor_opts, value="", label="Vendor (synced from Master Data)")
                .props("outlined dense")
                .classes("w-full")
            )
            due_in = (
                ui.input(
                    "Due Date (YYYY-MM-DD)", value=(date.today() + timedelta(days=30)).isoformat()
                )
                .props("outlined dense")
                .classes("w-full")
            )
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
                vendor = vendor_by_id.get(vendor_in.value or "")
                try:
                    due = date.fromisoformat((due_in.value or "").strip())
                    payload = VendorBillCreate(
                        bill_number=bnum_in.value or "",
                        vendor_invoice_ref=(invref_in.value or "").strip() or None,
                        vendor_id=vendor.partner_id if vendor else None,
                        vendor_code=vendor.code if vendor else None,
                        vendor_name=vendor.name if vendor else "",
                        bill_date=date.today(),
                        due_date=due,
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
                    notify_error("A vendor bill with that number already exists.")
                    return
                notify_success(f"Created draft vendor bill {payload.bill_number}.")
                bill_dialog.close()
                ui.navigate.to("/vendor-bills")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=bill_dialog.close).props("flat")
                ui.button("Save Draft Bill", on_click=_save_bill, color="primary")

        # Dialog: Record Partial or Full Payment
        pay_dialog = ui.dialog()
        pay_target: dict[str, uuid.UUID | None] = {"id": None}
        with pay_dialog, ui.card().classes("w-full max-w-md p-6"):
            pay_title = ui.label("Record Payment").classes("text-lg font-semibold mb-2")
            pay_amt = (
                ui.number("Payment Amount *", value=0.0, min=0.01, format="%.2f")
                .props("outlined dense")
                .classes("w-full")
            )
            pay_method = (
                ui.select(
                    ["bank_transfer", "corporate_card", "cash", "check"],
                    value="bank_transfer",
                    label="Method",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            pay_ref = ui.input("Payment Reference").props("outlined dense").classes("w-full")

            async def _submit_payment() -> None:
                bid = pay_target["id"]
                if bid is None:
                    return
                try:
                    await service.record_payment(
                        tenant_id=user.tenant_id,
                        bill_id=bid,
                        data=VendorBillPaymentInput(
                            amount=Decimal(str(pay_amt.value or 0)).quantize(Decimal("0.01")),
                            payment_method=pay_method.value or "bank_transfer",
                            reference=(pay_ref.value or "").strip(),
                        ),
                        actor=user,
                    )
                except (ValidationError, ValueError, LookupError) as exc:
                    notify_error(str(exc))
                    return
                notify_success("Payment recorded & posted to Accounting.")
                pay_dialog.close()
                ui.navigate.to("/vendor-bills")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=pay_dialog.close).props("flat")
                ui.button("Post Payment", on_click=_submit_payment, color="positive")

        open_ap = sum(
            (b.balance_due for b in bills if b.status in ("open", "partially_paid")),
            Decimal("0.00"),
        )
        overdue_ap = sum(
            (b.balance_due for b in bills if b.is_overdue),
            Decimal("0.00"),
        )
        partial_count = sum(1 for b in bills if b.status == "partially_paid")
        paid_total = sum((b.amount_paid for b in bills), Decimal("0.00"))

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Vendor Bills (AP)",
            active_route="/vendor-bills",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Open AP Balance", f"${open_ap:,.2f}", icon="account_balance_wallet")
                kpi_card("Overdue AP", f"${overdue_ap:,.2f}", icon="warning")
                kpi_card("Partially Paid", partial_count, icon="hourglass_bottom")
                kpi_card("Total Paid", f"${paid_total:,.2f}", icon="payments")

            with ui.tabs().classes("w-full") as tabs:
                bills_tab = ui.tab("Vendor Bills", icon="description")
                payments_tab = ui.tab("Payments Ledger", icon="payments")
                vendors_tab = ui.tab("Synced Vendors", icon="sync")

            with ui.tab_panels(tabs, value=bills_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(bills_tab).classes("p-0 pt-3 gap-3"):
                    if can_write:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button("New Vendor Bill", icon="add", on_click=bill_dialog.open)

                    if not bills:
                        empty_state(
                            "description",
                            "No vendor bills yet",
                            "Create a standalone bill or bill a PO in Purchasing.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "bill_number",
                                    "label": "Bill #",
                                    "field": "bill_number",
                                    "align": "left",
                                },
                                {
                                    "name": "source",
                                    "label": "Source",
                                    "field": "source",
                                    "align": "left",
                                },
                                {
                                    "name": "vendor",
                                    "label": "Vendor",
                                    "field": "vendor",
                                    "align": "left",
                                },
                                {
                                    "name": "due_date",
                                    "label": "Due",
                                    "field": "due_date",
                                    "align": "left",
                                },
                                {
                                    "name": "aging",
                                    "label": "Aging",
                                    "field": "aging",
                                    "align": "left",
                                },
                                {
                                    "name": "total",
                                    "label": "Total",
                                    "field": "total",
                                    "align": "right",
                                },
                                {
                                    "name": "balance",
                                    "label": "Balance",
                                    "field": "balance",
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
                                    "bill_number": b.bill_number,
                                    "source": b.source_type,
                                    "vendor": b.vendor_code or "-",
                                    "due_date": b.due_date.isoformat(),
                                    "aging": b.aging_bucket,
                                    "total": f"{b.currency} {b.total_amount:,.2f}",
                                    "balance": f"{b.currency} {b.balance_due:,.2f}",
                                    "status": b.status,
                                }
                                for b in bills
                            ],
                        )

                        actionable = [
                            b for b in bills if b.status in ("draft", "open", "partially_paid")
                        ]
                        if actionable:
                            with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                                ui.label("Actions (AP & Cash sync via Outbox)").classes(
                                    "text-sm font-semibold text-slate-700 mb-2"
                                )
                                for bill in actionable:
                                    with ui.row().classes(
                                        "items-center justify-between w-full flex-wrap gap-2 py-1"
                                    ):
                                        ui.label(
                                            f"{bill.bill_number} · {bill.vendor_name or 'N/A'} · "
                                            f"Due {bill.due_date} · "
                                            f"Bal {bill.currency} {bill.balance_due:,.2f} "
                                            f"[{bill.status}]"
                                        ).classes("text-sm text-slate-700")
                                        with ui.row().classes("gap-1"):
                                            if can_post and bill.status == "draft":

                                                async def _post(bid: uuid.UUID = bill.id) -> None:
                                                    await service.post_bill(
                                                        tenant_id=user.tenant_id,
                                                        bill_id=bid,
                                                        actor=user,
                                                    )
                                                    notify_success("Bill posted to AP.")
                                                    ui.navigate.to("/vendor-bills")

                                                ui.button(
                                                    "Post Bill",
                                                    icon="check_circle",
                                                    on_click=_post,
                                                    color="indigo",
                                                ).props("dense")
                                            if can_pay and bill.status in (
                                                "open",
                                                "partially_paid",
                                            ):

                                                def _open_pay(
                                                    bid: uuid.UUID = bill.id,
                                                    bnum: str = bill.bill_number,
                                                    bal: Decimal = bill.balance_due,
                                                ) -> None:
                                                    pay_target["id"] = bid
                                                    pay_title.text = f"Pay {bnum} (bal {bal:.2f})"
                                                    pay_amt.value = float(bal)
                                                    pay_dialog.open()

                                                ui.button(
                                                    "Record Payment",
                                                    icon="payments",
                                                    on_click=_open_pay,
                                                    color="positive",
                                                ).props("dense")

                with ui.tab_panel(payments_tab).classes("p-0 pt-3 gap-3"):
                    if not payments:
                        empty_state(
                            "payments",
                            "No vendor bill payments yet",
                            "Partial and full payments post here and to Accounting.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "payment_number",
                                    "label": "Payment #",
                                    "field": "payment_number",
                                    "align": "left",
                                },
                                {
                                    "name": "bill_number",
                                    "label": "Bill #",
                                    "field": "bill_number",
                                    "align": "left",
                                },
                                {
                                    "name": "amount",
                                    "label": "Amount",
                                    "field": "amount",
                                    "align": "right",
                                },
                                {
                                    "name": "method",
                                    "label": "Method",
                                    "field": "method",
                                    "align": "left",
                                },
                                {"name": "date", "label": "Date", "field": "date", "align": "left"},
                                {
                                    "name": "reference",
                                    "label": "Ref",
                                    "field": "reference",
                                    "align": "left",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(p.id),
                                    "payment_number": p.payment_number,
                                    "bill_number": p.bill_number,
                                    "amount": f"${p.amount:,.2f}",
                                    "method": p.payment_method,
                                    "date": p.payment_date.isoformat(),
                                    "reference": p.reference or "-",
                                }
                                for p in payments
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
