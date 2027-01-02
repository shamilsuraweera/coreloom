"""NiceGUI views for reporting (P&L, Balance Sheet, Cash Flow, and exports)."""

from __future__ import annotations

from nicegui import ui

from core.rbac import can_access_module, has_permission
from core.ui.components import data_table, empty_state, kpi_card, status_badge
from core.ui.shell import CoreContext, get_current_ui_user, get_tenant_name, render_shell
from modules.reporting.services import (
    ReportingService,
    render_balance_sheet_csv,
    render_pnl_csv,
)


def register_ui(ctx: CoreContext) -> None:
    """Mount NiceGUI pages for reporting."""

    @ui.page("/reporting")
    async def reporting_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        manifest = ctx.registry.get("reporting")
        if not can_access_module(
            user.permissions,
            "reporting",
            manifest.permissions if manifest else (),
            is_superuser=user.is_superuser,
        ):
            ui.label("403 — Access denied to reporting").classes("p-6 text-red-600")
            return

        tenant_name = await get_tenant_name(user.tenant_id)
        service = ReportingService()
        pnl = await service.get_pnl(user.tenant_id)
        bs = await service.get_balance_sheet(user.tenant_id)
        cf = await service.get_cash_flow(user.tenant_id)
        feed = await service.list_journal_feed(user.tenant_id, limit=50)
        can_export = has_permission(
            user.permissions, "reporting:statement:export", is_superuser=user.is_superuser
        )

        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Financial Statements & Reporting",
            active_route="/reporting",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Total Revenue", f"${pnl.total_revenue:,.2f}", icon="trending_up")
                kpi_card(
                    "Net Income",
                    f"${pnl.net_income:,.2f}",
                    icon="savings",
                    hint=f"Expenses: ${pnl.total_expenses:,.2f}",
                )
                kpi_card(
                    "Total Assets",
                    f"${bs.total_assets:,.2f}",
                    icon="account_balance",
                    hint="A = L + E balanced" if bs.is_balanced else "OUT OF BALANCE",
                )
                kpi_card("Ending Cash (1000)", f"${cf.ending_cash_balance:,.2f}", icon="payments")

            with ui.tabs().classes("w-full") as tabs:
                pnl_tab = ui.tab("Profit & Loss", icon="trending_up")
                bs_tab = ui.tab("Balance Sheet", icon="balance")
                cf_tab = ui.tab("Cash Flow", icon="payments")
                feed_tab = ui.tab("Journal Feed", icon="bolt")

            with ui.tab_panels(tabs, value=pnl_tab).classes("w-full bg-transparent"):
                with ui.tab_panel(pnl_tab).classes("p-0 pt-3 gap-3"):
                    if can_export:
                        with ui.row().classes("justify-end w-full gap-2 mb-2"):
                            ui.button(
                                "Export P&L CSV",
                                icon="download",
                                on_click=lambda: ui.download(
                                    render_pnl_csv(pnl).encode("utf-8"),
                                    filename="coreloom-pnl.csv",
                                ),
                            ).props("outline")
                    rows = [
                        {
                            "id": f"rev-{line.account_code}",
                            "section": "Revenue",
                            "code": line.account_code,
                            "name": line.account_name,
                            "balance": f"${line.balance:,.2f}",
                        }
                        for line in pnl.revenue_lines
                    ] + [
                        {
                            "id": f"exp-{line.account_code}",
                            "section": "Expense",
                            "code": line.account_code,
                            "name": line.account_name,
                            "balance": f"${line.balance:,.2f}",
                        }
                        for line in pnl.expense_lines
                    ]
                    if not rows:
                        empty_state(
                            "trending_up",
                            "No revenue or expense activity yet",
                            "Posted journals appear here via accounting.journal.posted.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "section",
                                    "label": "Section",
                                    "field": "section",
                                    "align": "left",
                                },
                                {
                                    "name": "code",
                                    "label": "GL Code",
                                    "field": "code",
                                    "align": "left",
                                },
                                {
                                    "name": "name",
                                    "label": "Account",
                                    "field": "name",
                                    "align": "left",
                                },
                                {
                                    "name": "balance",
                                    "label": "Balance",
                                    "field": "balance",
                                    "align": "right",
                                },
                            ],
                            rows=rows,
                        )
                        ui.label(
                            f"Revenue ${pnl.total_revenue:,.2f} - Expenses "
                            f"${pnl.total_expenses:,.2f} = Net Income ${pnl.net_income:,.2f}"
                        ).classes("text-sm font-semibold text-slate-800 mt-2")

                with ui.tab_panel(bs_tab).classes("p-0 pt-3 gap-3"):
                    with ui.row().classes("items-center justify-between w-full mb-2"):
                        status_badge(
                            "Equation Balanced (A = L + E)" if bs.is_balanced else "Unbalanced!",
                            color="positive" if bs.is_balanced else "negative",
                        )
                        if can_export:
                            ui.button(
                                "Export Balance Sheet CSV",
                                icon="download",
                                on_click=lambda: ui.download(
                                    render_balance_sheet_csv(bs).encode("utf-8"),
                                    filename="coreloom-balance-sheet.csv",
                                ),
                            ).props("outline")
                    bs_rows = (
                        [
                            {
                                "id": f"a-{line.account_code}",
                                "section": "Asset",
                                "code": line.account_code,
                                "name": line.account_name,
                                "balance": f"${line.balance:,.2f}",
                            }
                            for line in bs.asset_lines
                        ]
                        + [
                            {
                                "id": f"l-{line.account_code}",
                                "section": "Liability",
                                "code": line.account_code,
                                "name": line.account_name,
                                "balance": f"${line.balance:,.2f}",
                            }
                            for line in bs.liability_lines
                        ]
                        + [
                            {
                                "id": f"e-{line.account_code}",
                                "section": "Equity",
                                "code": line.account_code,
                                "name": line.account_name,
                                "balance": f"${line.balance:,.2f}",
                            }
                            for line in bs.equity_lines
                        ]
                        + [
                            {
                                "id": "current-ni",
                                "section": "Equity",
                                "code": "RE",
                                "name": "Current Period Net Income",
                                "balance": f"${bs.current_net_income:,.2f}",
                            }
                        ]
                    )
                    if not bs.asset_lines and not bs.liability_lines and not bs.equity_lines:
                        empty_state(
                            "balance",
                            "No balance sheet data yet",
                            "Run transactions across Sales, Purchasing, Expenses, or Bills.",
                        )
                    else:
                        data_table(
                            columns=[
                                {
                                    "name": "section",
                                    "label": "Section",
                                    "field": "section",
                                    "align": "left",
                                },
                                {
                                    "name": "code",
                                    "label": "GL Code",
                                    "field": "code",
                                    "align": "left",
                                },
                                {
                                    "name": "name",
                                    "label": "Account",
                                    "field": "name",
                                    "align": "left",
                                },
                                {
                                    "name": "balance",
                                    "label": "Balance",
                                    "field": "balance",
                                    "align": "right",
                                },
                            ],
                            rows=bs_rows,
                        )
                        ui.label(
                            f"Assets ${bs.total_assets:,.2f}  |  "
                            f"Liabilities + Equity ${bs.total_liabilities_and_equity:,.2f}"
                        ).classes("text-sm font-semibold text-slate-800 mt-2")

                with ui.tab_panel(cf_tab).classes("p-0 pt-3 gap-3"):
                    with ui.row().classes("w-full gap-4 flex-wrap mb-2"):
                        kpi_card("Cash Inflows", f"${cf.total_inflows:,.2f}", icon="arrow_downward")
                        kpi_card("Cash Outflows", f"${cf.total_outflows:,.2f}", icon="arrow_upward")
                        kpi_card("Net Cash Change", f"${cf.net_cash_change:,.2f}", icon="sync_alt")
                    if not cf.items:
                        empty_state(
                            "payments",
                            "No cash movements yet",
                            "Cash receipts and payments (GL 1000) appear here automatically.",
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
                                    "name": "direction",
                                    "label": "Type",
                                    "field": "direction",
                                    "align": "left",
                                },
                                {
                                    "name": "amount",
                                    "label": "Amount",
                                    "field": "amount",
                                    "align": "right",
                                },
                            ],
                            rows=[
                                {
                                    "id": f"{i.entry_number}-{idx}",
                                    "entry_number": i.entry_number,
                                    "date": i.entry_date,
                                    "description": i.description,
                                    "direction": i.direction,
                                    "amount": f"${i.amount:,.2f}",
                                }
                                for idx, i in enumerate(cf.items)
                            ],
                        )

                with ui.tab_panel(feed_tab).classes("p-0 pt-3 gap-3"):
                    if can_export:

                        async def _download_bundle() -> None:
                            blob = await service.export_statements_zstd(user.tenant_id)
                            ui.download(blob, filename="coreloom-statements.jsonl.zst")

                        with ui.row().classes("justify-end w-full mb-2"):
                            ui.button(
                                "Export Statements (.jsonl.zst)",
                                icon="archive",
                                on_click=_download_bundle,
                            ).props("outline")
                    if not feed:
                        empty_state(
                            "bolt",
                            "No ingested journal events yet",
                            "Events from accounting.journal.posted appear here.",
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
                            ],
                            rows=[
                                {
                                    "id": str(f.event_id),
                                    "entry_number": f.entry_number,
                                    "date": f.entry_date,
                                    "description": f.description,
                                    "debit": f"${f.total_debit}",
                                    "credit": f"${f.total_credit}",
                                }
                                for f in feed
                            ],
                        )
