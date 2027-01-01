"""NiceGUI views for the accounting module (CoA, double-entry journals, projections)."""

from __future__ import annotations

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
from modules.accounting.schemas import AccountCreate, JournalEntryCreate, JournalLineInput
from modules.accounting.services import AccountingService


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for accounting."""

    @ui.page("/accounting")
    async def accounting_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("accounting")
        if not can_access_module(
            user.permissions,
            "accounting",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to accounting").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = AccountingService(get_postgres_manager())
        accounts = await service.list_accounts(user.tenant_id)
        journals = await service.list_journal_entries(user.tenant_id)
        trial_balance = await service.get_trial_balance(user.tenant_id)
        item_projections = await service.list_item_projections(user.tenant_id)
        partner_projections = await service.list_partner_projections(user.tenant_id)

        can_write_acc = has_permission(
            user.permissions, "accounting:account:write", is_superuser=user.is_superuser
        )
        can_post_journal = has_permission(
            user.permissions, "accounting:journal:post", is_superuser=user.is_superuser
        )
        account_options = {a.code: f"{a.code} — {a.name}" for a in accounts}

        # Dialog: Create GL Account
        with ui.dialog() as acc_dialog, ui.card().classes("w-full max-w-md p-6"):
            ui.label("Create GL Account").classes("text-lg font-semibold mb-2")
            acode_in = ui.input("Account Code *").props("outlined dense").classes("w-full")
            aname_in = ui.input("Account Name *").props("outlined dense").classes("w-full")
            atype_in = (
                ui.select(
                    ["asset", "liability", "equity", "revenue", "expense"],
                    value="asset",
                    label="Account Type",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            acurr_in = ui.input("Currency", value="USD").props("outlined dense").classes("w-full")

            async def _save_account() -> None:
                try:
                    payload = AccountCreate(
                        code=acode_in.value or "",
                        name=aname_in.value or "",
                        account_type=atype_in.value or "asset",
                        currency=acurr_in.value or "USD",
                    )
                    await service.create_account(tenant_id=user.tenant_id, data=payload, actor=user)
                except (ValidationError, ValueError) as exc:
                    notify_error(f"Invalid account: {exc}")
                    return
                except IntegrityError:
                    notify_error("An account with that code already exists.")
                    return
                notify_success(f"Created GL account {payload.code}.")
                acc_dialog.close()
                ui.navigate.to("/accounting")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=acc_dialog.close).props("flat")
                ui.button("Save Account", on_click=_save_account, color="primary")

        # Dialog: Post Balanced Journal Entry (2-line quick composer)
        with ui.dialog() as journal_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Post Journal Entry (Double-Entry)").classes("text-lg font-semibold mb-2")
            jnum_in = (
                ui.input("Entry Number *", value=f"JE-{len(journals) + 1:04d}")
                .props("outlined dense")
                .classes("w-full")
            )
            jdesc_in = ui.input("Description *").props("outlined dense").classes("w-full")
            jref_in = ui.input("Reference (optional)").props("outlined dense").classes("w-full")
            jamt_in = (
                ui.number("Amount *", value=100.0, min=0.01, format="%.2f")
                .props("outlined dense")
                .classes("w-full")
            )
            with ui.row().classes("w-full gap-2"):
                debit_acc = (
                    ui.select(
                        account_options,
                        value=next(iter(account_options), None),
                        label="Debit Account",
                    )
                    .props("outlined dense")
                    .classes("flex-1")
                )
                credit_acc = (
                    ui.select(
                        account_options,
                        value=(
                            list(account_options.keys())[4] if len(account_options) > 4 else None
                        ),
                        label="Credit Account",
                    )
                    .props("outlined dense")
                    .classes("flex-1")
                )

            async def _post_journal() -> None:
                if not debit_acc.value or not credit_acc.value:
                    notify_error("Seed or create GL accounts before posting a journal entry.")
                    return
                amount = Decimal(str(jamt_in.value or 0)).quantize(Decimal("0.01"))
                try:
                    payload = JournalEntryCreate(
                        entry_number=jnum_in.value or "",
                        description=jdesc_in.value or "",
                        entry_date=date.today(),
                        reference=(jref_in.value or "").strip() or None,
                        lines=[
                            JournalLineInput(account_code=debit_acc.value, debit=amount),
                            JournalLineInput(account_code=credit_acc.value, credit=amount),
                        ],
                    )
                    await service.post_journal_entry(
                        tenant_id=user.tenant_id, data=payload, actor=user
                    )
                except (ValidationError, ValueError) as exc:
                    notify_error(f"Journal error: {exc}")
                    return
                except IntegrityError:
                    notify_error("A journal entry with that number already exists.")
                    return
                notify_success(f"Posted journal {payload.entry_number} ({amount:.2f}).")
                journal_dialog.close()
                ui.navigate.to("/accounting")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=journal_dialog.close).props("flat")
                ui.button("Post Entry", on_click=_post_journal, color="primary")

        total_posted_debits = sum((r.total_debit for r in trial_balance), Decimal("0.00"))
        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Accounting",
            active_route="/accounting",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("GL Accounts", len(accounts), icon="account_balance")
                kpi_card("Posted Journals", len(journals), icon="receipt_long")
                kpi_card("Total Debits", f"${total_posted_debits:,.2f}", icon="balance")
                kpi_card(
                    "Synced Items",
                    len(item_projections),
                    icon="sync",
                    hint=f"Partners: {len(partner_projections)}",
                )

            with ui.tabs().classes("w-full") as tabs:
                coa_tab = ui.tab("Chart of Accounts", icon="account_balance")
                journals_tab = ui.tab("Journal Entries", icon="receipt_long")
                tb_tab = ui.tab("Trial Balance", icon="balance")
                sync_tab = ui.tab("Synced Master Data", icon="sync")

            with ui.tab_panels(tabs, value=coa_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(coa_tab).classes("p-0 pt-3 gap-3"):
                    if can_write_acc:
                        with ui.row().classes("justify-end w-full gap-2 mb-2"):

                            async def _seed_coa() -> None:
                                created = await service.ensure_default_chart_of_accounts(
                                    user.tenant_id
                                )
                                notify_success(f"Seeded {created} default GL account(s).")
                                ui.navigate.to("/accounting")

                            ui.button(
                                "Seed Default CoA", icon="auto_fix_high", on_click=_seed_coa
                            ).props("outline")
                            ui.button("New Account", icon="add", on_click=acc_dialog.open)
                    if not accounts:
                        empty_state(
                            "account_balance",
                            "Chart of Accounts is empty",
                            "Click 'Seed Default CoA' to populate standard accounts.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "code", "label": "Code", "field": "code", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "currency",
                                    "label": "Currency",
                                    "field": "currency",
                                    "align": "left",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(a.id),
                                    "code": a.code,
                                    "name": a.name,
                                    "type": a.account_type,
                                    "currency": a.currency,
                                }
                                for a in accounts
                            ],
                        )

                with ui.tab_panel(journals_tab).classes("p-0 pt-3 gap-3"):
                    if can_post_journal:
                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button(
                                "New Journal Entry",
                                icon="post_add",
                                on_click=journal_dialog.open,
                            )
                    if not journals:
                        empty_state(
                            "receipt_long",
                            "No journal entries posted yet",
                            "Post a balanced double-entry journal to update the ledger.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "entry_number",
                                    "label": "Entry #",
                                    "field": "entry_number",
                                    "align": "left",
                                },
                                {"name": "date", "label": "Date", "field": "date", "align": "left"},
                                {
                                    "name": "description",
                                    "label": "Description",
                                    "field": "description",
                                    "align": "left",
                                },
                                {
                                    "name": "debit",
                                    "label": "Debits",
                                    "field": "debit",
                                    "align": "right",
                                },
                                {
                                    "name": "credit",
                                    "label": "Credits",
                                    "field": "credit",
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
                                    "id": str(j.id),
                                    "entry_number": j.entry_number,
                                    "date": j.entry_date.isoformat(),
                                    "description": j.description,
                                    "debit": f"{j.total_debit:,.2f}",
                                    "credit": f"{j.total_credit:,.2f}",
                                    "status": j.status,
                                }
                                for j in journals
                            ],
                        )

                with ui.tab_panel(tb_tab).classes("p-0 pt-3 gap-3"):
                    if not trial_balance:
                        empty_state(
                            "balance",
                            "No accounts to summarize",
                            "Seed GL accounts and post entries to view the trial balance.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "code", "label": "Code", "field": "code", "align": "left"},
                                {
                                    "name": "name",
                                    "label": "Account",
                                    "field": "name",
                                    "align": "left",
                                },
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "debit",
                                    "label": "Debit",
                                    "field": "debit",
                                    "align": "right",
                                },
                                {
                                    "name": "credit",
                                    "label": "Credit",
                                    "field": "credit",
                                    "align": "right",
                                },
                                {
                                    "name": "balance",
                                    "label": "Net Balance",
                                    "field": "balance",
                                    "align": "right",
                                },
                            ],
                            rows=[
                                {
                                    "id": str(r.account_id),
                                    "code": r.code,
                                    "name": r.name,
                                    "type": r.account_type,
                                    "debit": f"{r.total_debit:,.2f}",
                                    "credit": f"{r.total_credit:,.2f}",
                                    "balance": f"{r.net_balance:,.2f}",
                                }
                                for r in trial_balance
                            ],
                        )

                with ui.tab_panel(sync_tab).classes("p-0 pt-3 gap-4"):
                    ui.label("Items Projected from master_data Events (MongoDB)").classes(
                        "text-sm font-semibold text-slate-700"
                    )
                    if not item_projections:
                        empty_state(
                            "inventory_2",
                            "No synced items yet",
                            "Create an item in Master Data; the outbox worker syncs it here.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "sku", "label": "SKU", "field": "sku", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {
                                    "name": "price",
                                    "label": "Base Price",
                                    "field": "price",
                                    "align": "right",
                                },
                                {
                                    "name": "account",
                                    "label": "Default GL",
                                    "field": "account",
                                    "align": "left",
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
                                    "id": str(p.item_id),
                                    "sku": p.sku,
                                    "name": p.name,
                                    "price": f"{p.currency} {p.base_price}",
                                    "account": p.default_account_code,
                                    "synced": p.synced_at.isoformat(timespec="seconds"),
                                }
                                for p in item_projections
                            ],
                        )

                    ui.label("Partners Projected from master_data Events (MongoDB)").classes(
                        "text-sm font-semibold text-slate-700 mt-4"
                    )
                    if not partner_projections:
                        empty_state(
                            "groups",
                            "No synced partners yet",
                            "Create a partner in Master Data to auto-map AR/AP control accounts.",
                        )
                    else:
                        data_table(
                            columns=[
                                {"name": "code", "label": "Code", "field": "code", "align": "left"},
                                {"name": "name", "label": "Name", "field": "name", "align": "left"},
                                {"name": "type", "label": "Type", "field": "type", "align": "left"},
                                {
                                    "name": "control",
                                    "label": "Control GL",
                                    "field": "control",
                                    "align": "left",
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
                                    "id": str(p.partner_id),
                                    "code": p.code,
                                    "name": p.name,
                                    "type": p.partner_type,
                                    "control": p.default_control_account,
                                    "synced": p.synced_at.isoformat(timespec="seconds"),
                                }
                                for p in partner_projections
                            ],
                        )
