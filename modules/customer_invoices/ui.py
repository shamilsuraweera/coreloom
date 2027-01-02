"""NiceGUI views for customer_invoices (unified AR ledger, aging, partial payments)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from nicegui import ui
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from core.database import get_postgres_manager
from core.rbac import can_access_module, has_permission
from core.ui.components import data_table, empty_state, kpi_card, notify_error, notify_success
from core.ui.shell import CoreContext, get_current_ui_user, get_tenant_name, render_shell
from modules.customer_invoices.schemas import CustomerInvoiceCreate, CustomerInvoicePaymentInput
from modules.customer_invoices.services import CustomerInvoicesService


def _parse_tags(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()]


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for customer_invoices."""

    @ui.page("/customer-invoices")
    async def customer_invoices_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("customer_invoices")
        if not can_access_module(
            user.permissions,
            "customer_invoices",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to customer_invoices").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = CustomerInvoicesService(get_postgres_manager())
        invoices = await service.list_invoices(user.tenant_id)
        payments = await service.list_payments(user.tenant_id)
        customers = await service.list_customers(user.tenant_id)

        can_write = has_permission(
            user.permissions, "customer_invoices:invoice:write", is_superuser=user.is_superuser
        )
        can_post = has_permission(
            user.permissions, "customer_invoices:invoice:post", is_superuser=user.is_superuser
        )
        can_pay = has_permission(
            user.permissions, "customer_invoices:invoice:pay", is_superuser=user.is_superuser
        )

        cust_by_id = {str(c.partner_id): c for c in customers}
        cust_opts = {"": "— None —"} | {
            str(c.partner_id): f"{c.code} — {c.name}" for c in customers
        }

        with ui.dialog() as inv_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Create Standalone Customer Invoice").classes("text-lg font-semibold mb-2")
            inum_in = (
                ui.input("Invoice # *", value=f"CI-{len(invoices) + 1:04d}")
                .props("outlined dense")
                .classes("w-full")
            )
            cust_in = (
                ui.select(cust_opts, value="", label="Customer (synced from Master Data)")
                .props("outlined dense")
                .classes("w-full")
            )
            rev_in = (
                ui.select(
                    {"4000": "4000 — Product Revenue", "4100": "4100 — Service Revenue"},
                    value="4000",
                    label="Revenue Account",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            due_in = (
                ui.input(
                    "Due Date (YYYY-MM-DD)",
                    value=(date.today() + timedelta(days=30)).isoformat(),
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

            async def _save_invoice() -> None:
                customer = cust_by_id.get(cust_in.value or "")
                try:
                    due = date.fromisoformat((due_in.value or "").strip())
                    payload = CustomerInvoiceCreate(
                        invoice_number=inum_in.value or "",
                        customer_id=customer.partner_id if customer else None,
                        customer_code=customer.code if customer else None,
                        customer_name=customer.name if customer else "",
                        revenue_account_code=rev_in.value or "4000",
                        invoice_date=date.today(),
                        due_date=due,
                        amount=Decimal(str(amt_in.value or 0)).quantize(Decimal("0.01")),
                        tax_amount=Decimal(str(tax_in.value or 0)).quantize(Decimal("0.01")),
                        currency=curr_in.value or "USD",
                        tags=_parse_tags(tags_in.value or ""),
                        notes=(notes_in.value or "").strip(),
                    )
                    await service.create_invoice(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError) as exc:
                    notify_error(str(exc))
                    return
                except IntegrityError:
                    notify_error("An invoice with that number already exists.")
                    return
                notify_success(f"Created draft invoice {payload.invoice_number}.")
                inv_dialog.close()
                ui.navigate.to("/customer-invoices")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=inv_dialog.close).props("flat")
                ui.button("Save Draft Invoice", on_click=_save_invoice, color="primary")

        pay_dialog = ui.dialog()
        pay_target: dict[str, uuid.UUID | None] = {"id": None}
        with pay_dialog, ui.card().classes("w-full max-w-md p-6"):
            pay_title = ui.label("Record Receipt").classes("text-lg font-semibold mb-2")
            pay_amt = (
                ui.number("Amount Received *", value=0.0, min=0.01, format="%.2f")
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
                iid = pay_target["id"]
                if iid is None:
                    return
                try:
                    await service.record_payment(
                        tenant_id=user.tenant_id,
                        invoice_id=iid,
                        data=CustomerInvoicePaymentInput(
                            amount=Decimal(str(pay_amt.value or 0)).quantize(Decimal("0.01")),
                            payment_method=pay_method.value or "bank_transfer",
                            reference=(pay_ref.value or "").strip(),
                        ),
                        actor=user,
                    )
                except (ValidationError, ValueError, LookupError) as exc:
                    notify_error(str(exc))
                    return
                notify_success("Receipt recorded & posted to Accounting.")
                pay_dialog.close()
                ui.navigate.to("/customer-invoices")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=pay_dialog.close).props("flat")
                ui.button("Post Receipt", on_click=_submit_payment, color="positive")

        open_ar = sum(
            (i.balance_due for i in invoices if i.status in ("open", "partially_paid")),
            Decimal("0.00"),
        )
        overdue_ar = sum((i.balance_due for i in invoices if i.is_overdue), Decimal("0.00"))
        partial_count = sum(1 for i in invoices if i.status == "partially_paid")
        collected_total = sum((i.amount_paid for i in invoices), Decimal("0.00"))

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Customer Invoices (AR)",
            active_route="/customer-invoices",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Open AR Balance", f"${open_ar:,.2f}", icon="account_balance_wallet")
                kpi_card("Overdue AR", f"${overdue_ar:,.2f}", icon="warning")
                kpi_card("Partially Paid", partial_count, icon="hourglass_bottom")
                kpi_card("Total Collected", f"${collected_total:,.2f}", icon="payments")

            with ui.tabs().classes("w-full") as tabs:
                inv_tab = ui.tab("Invoices", icon="receipt_long")
                pay_tab = ui.tab("Receipts Ledger", icon="payments")
                cust_tab = ui.tab("Synced Customers", icon="sync")

            with ui.tab_panels(tabs, value=inv_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(inv_tab).classes("p-0 pt-3 gap-3"):
                    if can_write:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button("New Invoice", icon="add", on_click=inv_dialog.open)

                    if not invoices:
                        empty_state(
                            "receipt_long",
                            "No customer invoices yet",
                            "Create a standalone invoice or invoice a Sales Order.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "invoice_number",
                                    "label": "Invoice #",
                                    "field": "invoice_number",
                                    "align": "left",
                                },
                                {
                                    "name": "source",
                                    "label": "Source",
                                    "field": "source",
                                    "align": "left",
                                },
                                {
                                    "name": "customer",
                                    "label": "Customer",
                                    "field": "customer",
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
                                    "id": str(i.id),
                                    "invoice_number": i.invoice_number,
                                    "source": i.source_type,
                                    "customer": i.customer_code or "-",
                                    "due_date": i.due_date.isoformat(),
                                    "aging": i.aging_bucket,
                                    "total": f"{i.currency} {i.total_amount:,.2f}",
                                    "balance": f"{i.currency} {i.balance_due:,.2f}",
                                    "status": i.status,
                                }
                                for i in invoices
                            ],
                        )

                        actionable = [
                            i for i in invoices if i.status in ("draft", "open", "partially_paid")
                        ]
                        if actionable:
                            with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                                ui.label("Actions (AR & Cash sync via Outbox)").classes(
                                    "text-sm font-semibold text-slate-700 mb-2"
                                )
                                for inv in actionable:
                                    with ui.row().classes(
                                        "items-center justify-between w-full flex-wrap gap-2 py-1"
                                    ):
                                        ui.label(
                                            f"{inv.invoice_number} · {inv.customer_name or 'N/A'} "
                                            f"· Due {inv.due_date} · "
                                            f"Bal {inv.currency} {inv.balance_due:,.2f} "
                                            f"[{inv.status}]"
                                        ).classes("text-sm text-slate-700")
                                        with ui.row().classes("gap-1"):
                                            if can_post and inv.status == "draft":

                                                async def _post(iid: uuid.UUID = inv.id) -> None:
                                                    await service.post_invoice(
                                                        tenant_id=user.tenant_id,
                                                        invoice_id=iid,
                                                        actor=user,
                                                    )
                                                    notify_success("Invoice posted to AR.")
                                                    ui.navigate.to("/customer-invoices")

                                                ui.button(
                                                    "Post Invoice",
                                                    icon="check_circle",
                                                    on_click=_post,
                                                    color="indigo",
                                                ).props("dense")
                                            if can_pay and inv.status in (
                                                "open",
                                                "partially_paid",
                                            ):

                                                def _open_pay(
                                                    iid: uuid.UUID = inv.id,
                                                    inum: str = inv.invoice_number,
                                                    bal: Decimal = inv.balance_due,
                                                ) -> None:
                                                    pay_target["id"] = iid
                                                    pay_title.text = f"Receive {inum} ({bal:.2f})"
                                                    pay_amt.value = float(bal)
                                                    pay_dialog.open()

                                                ui.button(
                                                    "Record Receipt",
                                                    icon="payments",
                                                    on_click=_open_pay,
                                                    color="positive",
                                                ).props("dense")

                with ui.tab_panel(pay_tab).classes("p-0 pt-3 gap-3"):
                    if not payments:
                        empty_state(
                            "payments",
                            "No receipts recorded yet",
                            "Partial and full customer receipts appear here.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "payment_number",
                                    "label": "Receipt #",
                                    "field": "payment_number",
                                    "align": "left",
                                },
                                {
                                    "name": "invoice_number",
                                    "label": "Invoice #",
                                    "field": "invoice_number",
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
                                    "invoice_number": p.invoice_number,
                                    "amount": f"${p.amount:,.2f}",
                                    "method": p.payment_method,
                                    "date": p.payment_date.isoformat(),
                                    "reference": p.reference or "-",
                                }
                                for p in payments
                            ],
                        )

                with ui.tab_panel(cust_tab).classes("p-0 pt-3 gap-3"):
                    if not customers:
                        empty_state(
                            "groups",
                            "No synced customers yet",
                            "Create a customer partner in Master Data.",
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
