"""NiceGUI views for Banking & Reconciliation."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from nicegui import ui
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from core.database import get_postgres_manager
from core.rbac import can_access_module, has_permission
from core.ui.components import data_table, empty_state, kpi_card, notify_error, notify_success
from core.ui.shell import CoreContext, get_current_ui_user, get_tenant_name, render_shell
from modules.banking.schemas import (
    BankAccountCreate,
    BankAdjustmentCreate,
    MatchPairRequest,
    ReconciliationSessionCreate,
)
from modules.banking.services import BankingService, compute_match_suggestions


def _parse_tags(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()]


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for banking."""

    @ui.page("/banking")
    async def banking_page(account_id: str | None = None) -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("banking")
        if not can_access_module(
            user.permissions,
            "banking",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to banking").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = BankingService(get_postgres_manager())
        accounts = await service.list_accounts(user.tenant_id)

        can_write = has_permission(
            user.permissions, "banking:account:write", is_superuser=user.is_superuser
        )
        can_import = has_permission(
            user.permissions, "banking:statement:import", is_superuser=user.is_superuser
        )
        can_reconcile = has_permission(
            user.permissions, "banking:reconciliation:reconcile", is_superuser=user.is_superuser
        )

        selected = None
        if account_id:
            try:
                target_uuid = uuid.UUID(account_id)
                selected = next((a for a in accounts if a.id == target_uuid), None)
            except ValueError:
                selected = None
        if selected is None and accounts:
            selected = accounts[0]

        stmt_lines = (
            await service.list_statement_lines(user.tenant_id, selected.id) if selected else []
        )
        movements = (
            await service.list_ledger_movements(user.tenant_id, selected.gl_account_code)
            if selected
            else []
        )
        summary = (
            await service.get_reconciliation_summary(user.tenant_id, selected.id)
            if selected
            else None
        )
        sessions = await service.list_sessions(user.tenant_id, selected.id) if selected else []
        suggestions = compute_match_suggestions(stmt_lines, movements) if selected else []

        # Create Bank Account dialog
        with ui.dialog() as acc_dialog, ui.card().classes("w-full max-w-lg p-6"):
            ui.label("Add Bank Account").classes("text-lg font-semibold mb-2")
            code_in = (
                ui.input("Account Code *", value=f"BNK-{len(accounts) + 1:02d}")
                .props("outlined dense")
                .classes("w-full")
            )
            name_in = (
                ui.input("Account Name *", placeholder="Main Operating Checking")
                .props("outlined dense")
                .classes("w-full")
            )
            with ui.row().classes("w-full gap-2"):
                inst_in = ui.input("Institution").props("outlined dense").classes("flex-1")
                last4_in = ui.input("Last 4 Digits").props("outlined dense").classes("w-32")
            with ui.row().classes("w-full gap-2"):
                gl_in = (
                    ui.input("GL Account Code", value="1000")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                open_in = (
                    ui.number("Opening Balance", value=0.0, format="%.2f")
                    .props("outlined dense")
                    .classes("flex-1")
                )
                curr_in = ui.input("Curr", value="USD").props("outlined dense").classes("w-24")
            tags_in = ui.input("Tags (comma-separated)").props("outlined dense").classes("w-full")
            notes_in = (
                ui.textarea("Notes (MongoDB)").props("outlined dense rows=2").classes("w-full")
            )

            async def _save_account() -> None:
                try:
                    payload = BankAccountCreate(
                        account_code=code_in.value or "",
                        name=name_in.value or "",
                        institution=inst_in.value or "",
                        account_number_last4=last4_in.value or "",
                        gl_account_code=gl_in.value or "1000",
                        currency=curr_in.value or "USD",
                        opening_balance=Decimal(str(open_in.value or 0)).quantize(Decimal("0.01")),
                        tags=_parse_tags(tags_in.value or ""),
                        notes=(notes_in.value or "").strip(),
                    )
                    created = await service.create_account(
                        tenant_id=user.tenant_id, data=payload, actor=user
                    )
                except (ValidationError, ValueError) as exc:
                    notify_error(str(exc))
                    return
                except IntegrityError:
                    notify_error("A bank account with that code already exists.")
                    return
                notify_success(f"Created bank account {created.account_code}.")
                acc_dialog.close()
                ui.navigate.to(f"/banking?account_id={created.id}")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=acc_dialog.close).props("flat")
                ui.button("Save Account", on_click=_save_account, color="primary")

        # CSV Statement Import dialog
        with ui.dialog() as import_dialog, ui.card().classes("w-full max-w-xl p-6"):
            ui.label("Import Bank Statement CSV").classes("text-lg font-semibold mb-1")
            ui.label("Columns: date,description,amount[,external_ref][,balance_after]").classes(
                "text-xs text-slate-500 mb-2"
            )
            fname_in = (
                ui.input("Filename", value="statement.csv")
                .props("outlined dense")
                .classes("w-full")
            )
            sample_csv = (
                "date,description,amount,external_ref\n"
                f"{date.today().isoformat()},Customer Wire Payment,250.00,BANK-001\n"
                f"{date.today().isoformat()},Monthly Bank Fee,-15.00,BANK-002"
            )
            csv_in = (
                ui.textarea("Paste CSV Rows", value=sample_csv)
                .props("outlined dense rows=6")
                .classes("w-full font-mono text-xs")
            )

            async def _run_import() -> None:
                if selected is None:
                    return
                try:
                    res = await service.import_statement_csv(
                        tenant_id=user.tenant_id,
                        bank_account_id=selected.id,
                        filename=fname_in.value or "statement.csv",
                        csv_content=csv_in.value or "",
                        actor=user,
                    )
                except (ValidationError, ValueError, LookupError) as exc:
                    notify_error(str(exc))
                    return
                notify_success(
                    f"Imported {res.imported_count} line(s) "
                    f"({res.skipped_duplicates} duplicate(s) skipped)."
                )
                import_dialog.close()
                ui.navigate.to(f"/banking?account_id={selected.id}")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=import_dialog.close).props("flat")
                ui.button("Import CSV", on_click=_run_import, color="primary")

        # Close Reconciliation Session dialog
        with ui.dialog() as close_dialog, ui.card().classes("w-full max-w-md p-6"):
            ui.label("Close Reconciliation Session").classes("text-lg font-semibold mb-2")
            rec_date_in = (
                ui.input("Statement Date (YYYY-MM-DD)", value=date.today().isoformat())
                .props("outlined dense")
                .classes("w-full")
            )
            rec_bal_in = (
                ui.number(
                    "Statement Ending Balance",
                    value=float(summary.statement_ending_balance) if summary else 0.0,
                    format="%.2f",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            rec_notes_in = ui.textarea("Notes").props("outlined dense rows=2").classes("w-full")

            async def _close_session() -> None:
                if selected is None:
                    return
                try:
                    rec = await service.close_reconciliation_session(
                        tenant_id=user.tenant_id,
                        bank_account_id=selected.id,
                        data=ReconciliationSessionCreate(
                            statement_date=date.fromisoformat((rec_date_in.value or "").strip()),
                            statement_ending_balance=Decimal(str(rec_bal_in.value or 0)).quantize(
                                Decimal("0.01")
                            ),
                            notes=(rec_notes_in.value or "").strip(),
                        ),
                        actor=user,
                    )
                except (ValidationError, ValueError, LookupError) as exc:
                    notify_error(str(exc))
                    return
                notify_success(f"Closed session {rec.session_number} (diff {rec.difference:.2f}).")
                close_dialog.close()
                ui.navigate.to(f"/banking?account_id={selected.id}")

            with ui.row().classes("justify-end w-full gap-2 mt-4"):
                ui.button("Cancel", on_click=close_dialog.close).props("flat")
                ui.button("Sign Off", on_click=_close_session, color="positive")

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Banking & Reconciliation",
            active_route="/banking",
        ):
            with ui.row().classes("w-full items-center justify-between flex-wrap gap-2"):
                if accounts:
                    acc_opts = {
                        str(a.id): (f"{a.account_code} — {a.name} (GL {a.gl_account_code})")
                        for a in accounts
                    }
                    ui.select(
                        acc_opts,
                        value=str(selected.id) if selected else None,
                        label="Active Bank Account",
                        on_change=lambda e: ui.navigate.to(f"/banking?account_id={e.value}"),
                    ).props("outlined dense").classes("min-w-[300px]")
                with ui.row().classes("gap-2"):
                    if can_write:
                        ui.button("New Account", icon="add", on_click=acc_dialog.open)
                    if can_import and selected:
                        ui.button(
                            "Import CSV",
                            icon="upload_file",
                            on_click=import_dialog.open,
                            color="indigo",
                        )
                    if can_reconcile and selected:

                        async def _auto_match() -> None:
                            res = await service.auto_match(
                                tenant_id=user.tenant_id,
                                bank_account_id=selected.id,
                                actor=user,
                            )
                            notify_success(f"Auto-matched {res.matched_count} pair(s).")
                            ui.navigate.to(f"/banking?account_id={selected.id}")

                        ui.button(
                            "Auto-Match",
                            icon="auto_fix_high",
                            on_click=_auto_match,
                            color="teal",
                        )
                        ui.button(
                            "Close Session",
                            icon="verified",
                            on_click=close_dialog.open,
                            color="positive",
                        )

            if not accounts or selected is None or summary is None:
                empty_state(
                    "account_balance_wallet",
                    "No bank accounts yet",
                    "Add a bank account mapped to GL 1000 to start reconciling.",
                )
            else:
                with ui.row().classes("w-full gap-4 flex-wrap"):
                    kpi_card("Book Balance (GL)", f"${summary.book_balance:,.2f}", icon="menu_book")
                    kpi_card(
                        "Reconciled Balance",
                        f"${summary.reconciled_balance:,.2f}",
                        icon="check_circle",
                    )
                    kpi_card(
                        "Unmatched Stmt / Book",
                        f"{summary.unmatched_statement_count} / {summary.unmatched_book_count}",
                        icon="compare_arrows",
                    )
                    kpi_card("Difference", f"${summary.difference:,.2f}", icon="difference")

                with ui.tabs().classes("w-full") as tabs:
                    stmt_tab = ui.tab("Statement Lines", icon="receipt")
                    match_tab = ui.tab("Match Suggestions", icon="compare_arrows")
                    gl_tab = ui.tab("Book Cash Ledger", icon="menu_book")
                    sess_tab = ui.tab("Reconciliation History", icon="history")

                with ui.tab_panels(tabs, value=stmt_tab).classes("w-full bg-transparent"):
                    with ui.tab_panel(stmt_tab).classes("p-0 pt-3 gap-3"):
                        if not stmt_lines:
                            empty_state(
                                "upload_file",
                                "No statement lines imported yet",
                                "Click Import CSV to load bank statement transactions.",
                            )
                        else:
                            data_table(
                                columns=[
                                    {
                                        "name": "date",
                                        "label": "Date",
                                        "field": "date",
                                        "align": "left",
                                    },
                                    {
                                        "name": "ref",
                                        "label": "Ref",
                                        "field": "ref",
                                        "align": "left",
                                    },
                                    {
                                        "name": "desc",
                                        "label": "Description",
                                        "field": "desc",
                                        "align": "left",
                                    },
                                    {
                                        "name": "amount",
                                        "label": "Amount",
                                        "field": "amount",
                                        "align": "right",
                                    },
                                    {
                                        "name": "status",
                                        "label": "Status",
                                        "field": "status",
                                        "align": "left",
                                    },
                                    {
                                        "name": "journal",
                                        "label": "Matched GL #",
                                        "field": "journal",
                                        "align": "left",
                                    },
                                ],
                                rows=[
                                    {
                                        "id": str(ln.id),
                                        "date": ln.txn_date.isoformat(),
                                        "ref": ln.external_ref,
                                        "desc": ln.description,
                                        "amount": f"{ln.amount:,.2f}",
                                        "status": ln.status,
                                        "journal": ln.matched_entry_number or "-",
                                    }
                                    for ln in stmt_lines
                                ],
                            )

                            unmatched = [ln for ln in stmt_lines if ln.status == "unmatched"]
                            if can_reconcile and unmatched:
                                with ui.card().classes("w-full p-4 border border-slate-200 mt-2"):
                                    ui.label(
                                        "Unmatched Actions (Bank Fee / Interest posts via Outbox)"
                                    ).classes("text-sm font-semibold text-slate-700 mb-2")
                                    for ln in unmatched:
                                        with ui.row().classes(
                                            "items-center justify-between w-full gap-2 py-1"
                                        ):
                                            ui.label(
                                                f"{ln.txn_date} · {ln.external_ref} · "
                                                f"{ln.description} · {ln.amount:,.2f}"
                                            ).classes("text-sm text-slate-700")
                                            with ui.row().classes("gap-1"):
                                                btn_label = (
                                                    "Post Fee (5000)"
                                                    if ln.amount < 0
                                                    else "Post Income (4100)"
                                                )

                                                async def _post_adj(
                                                    lid: uuid.UUID = ln.id,
                                                ) -> None:
                                                    await service.post_adjustment_from_line(
                                                        tenant_id=user.tenant_id,
                                                        data=BankAdjustmentCreate(
                                                            statement_line_id=lid
                                                        ),
                                                        actor=user,
                                                    )
                                                    notify_success(
                                                        "Adjustment queued to Accounting."
                                                    )
                                                    ui.navigate.to(
                                                        f"/banking?account_id={selected.id}"
                                                    )

                                                async def _ignore(
                                                    lid: uuid.UUID = ln.id,
                                                ) -> None:
                                                    await service.ignore_line(
                                                        tenant_id=user.tenant_id,
                                                        statement_line_id=lid,
                                                        actor=user,
                                                    )
                                                    notify_success("Statement line ignored.")
                                                    ui.navigate.to(
                                                        f"/banking?account_id={selected.id}"
                                                    )

                                                ui.button(
                                                    btn_label,
                                                    icon="post_add",
                                                    on_click=_post_adj,
                                                    color="indigo",
                                                ).props("dense")
                                                ui.button(
                                                    "Ignore",
                                                    icon="visibility_off",
                                                    on_click=_ignore,
                                                ).props("dense flat")

                    with ui.tab_panel(match_tab).classes("p-0 pt-3 gap-3"):
                        if not suggestions:
                            empty_state(
                                "check_circle",
                                "No match suggestions right now",
                                "Exact-amount unmatched statement and book pairs appear here.",
                            )
                        else:
                            for s in suggestions[:30]:
                                with ui.card().classes(
                                    "w-full p-3 border border-slate-200 flex-row "
                                    "items-center justify-between"
                                ):
                                    ui.label(
                                        f"Score {s.score}% · {s.amount:,.2f} · "
                                        f"Stmt: {s.statement_description} ↔ "
                                        f"Book: {s.entry_number} ({s.date_diff_days}d)"
                                    ).classes("text-sm text-slate-700")
                                    if can_reconcile:

                                        async def _match(
                                            sid: uuid.UUID = s.statement_line_id,
                                            mid: uuid.UUID = s.ledger_movement_id,
                                        ) -> None:
                                            await service.match_pair(
                                                tenant_id=user.tenant_id,
                                                pair=MatchPairRequest(
                                                    statement_line_id=sid,
                                                    ledger_movement_id=mid,
                                                ),
                                                actor=user,
                                            )
                                            notify_success("Pair reconciled.")
                                            ui.navigate.to(f"/banking?account_id={selected.id}")

                                        ui.button(
                                            "Match", icon="link", on_click=_match, color="positive"
                                        ).props("dense")

                    with ui.tab_panel(gl_tab).classes("p-0 pt-3 gap-3"):
                        if not movements:
                            empty_state(
                                "menu_book",
                                "No book cash movements yet",
                                f"Post journals touching GL {selected.gl_account_code}.",
                            )
                        else:
                            data_table(
                                columns=[
                                    {
                                        "name": "date",
                                        "label": "Date",
                                        "field": "date",
                                        "align": "left",
                                    },
                                    {
                                        "name": "entry",
                                        "label": "Journal #",
                                        "field": "entry",
                                        "align": "left",
                                    },
                                    {
                                        "name": "desc",
                                        "label": "Description",
                                        "field": "desc",
                                        "align": "left",
                                    },
                                    {
                                        "name": "amount",
                                        "label": "Amount",
                                        "field": "amount",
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
                                        "id": str(m.id),
                                        "date": m.entry_date.isoformat(),
                                        "entry": m.entry_number,
                                        "desc": m.description,
                                        "amount": f"{m.amount:,.2f}",
                                        "status": m.status,
                                    }
                                    for m in movements
                                ],
                            )

                    with ui.tab_panel(sess_tab).classes("p-0 pt-3 gap-3"):
                        if not sessions:
                            empty_state(
                                "history",
                                "No closed sessions yet",
                                "Sign off a reconciliation period to capture an audit snapshot.",
                            )
                        else:
                            data_table(
                                columns=[
                                    {
                                        "name": "num",
                                        "label": "Session #",
                                        "field": "num",
                                        "align": "left",
                                    },
                                    {
                                        "name": "date",
                                        "label": "Stmt Date",
                                        "field": "date",
                                        "align": "left",
                                    },
                                    {
                                        "name": "stmt",
                                        "label": "Stmt End",
                                        "field": "stmt",
                                        "align": "right",
                                    },
                                    {
                                        "name": "rec",
                                        "label": "Reconciled",
                                        "field": "rec",
                                        "align": "right",
                                    },
                                    {
                                        "name": "diff",
                                        "label": "Diff",
                                        "field": "diff",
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
                                        "id": str(r.id),
                                        "num": r.session_number,
                                        "date": r.statement_date.isoformat(),
                                        "stmt": f"{r.statement_ending_balance:,.2f}",
                                        "rec": f"{r.reconciled_balance:,.2f}",
                                        "diff": f"{r.difference:,.2f}",
                                        "status": r.status,
                                    }
                                    for r in sessions
                                ],
                            )
