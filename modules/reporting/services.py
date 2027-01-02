"""CQRS financial statements, CSV & Python 3.14 `compression.zstd` exports for reporting."""

from __future__ import annotations

import compression.zstd as zstd
import csv
import io
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from core.events import DomainEvent
from modules.reporting.repositories import ReportingRepository
from modules.reporting.schemas import (
    BalanceSheetReport,
    CashFlowItem,
    CashFlowReport,
    JournalFeedItem,
    ProfitAndLossReport,
    StatementLine,
)

ZERO = Decimal("0.00")


def _build_pnl_from_balances(rows: list[dict[str, Any]]) -> ProfitAndLossReport:
    revenue_lines: list[StatementLine] = []
    expense_lines: list[StatementLine] = []
    for row in rows:
        acc_type = str(row["account_type"])
        dr = Decimal(str(row["total_debit"]))
        cr = Decimal(str(row["total_credit"]))
        if acc_type == "revenue":
            bal = (cr - dr).quantize(ZERO)
            revenue_lines.append(
                StatementLine(
                    account_code=str(row["account_code"]),
                    account_name=str(row["account_name"]),
                    account_type=acc_type,
                    balance=bal,
                )
            )
        elif acc_type == "expense":
            bal = (dr - cr).quantize(ZERO)
            expense_lines.append(
                StatementLine(
                    account_code=str(row["account_code"]),
                    account_name=str(row["account_name"]),
                    account_type=acc_type,
                    balance=bal,
                )
            )

    total_rev = sum((line.balance for line in revenue_lines), ZERO)
    total_exp = sum((line.balance for line in expense_lines), ZERO)
    return ProfitAndLossReport(
        revenue_lines=revenue_lines,
        expense_lines=expense_lines,
        total_revenue=total_rev,
        total_expenses=total_exp,
        net_income=total_rev - total_exp,
        generated_at=datetime.now(UTC),
    )


def _build_balance_sheet_from_balances(rows: list[dict[str, Any]]) -> BalanceSheetReport:
    pnl = _build_pnl_from_balances(rows)
    assets: list[StatementLine] = []
    liabilities: list[StatementLine] = []
    equity: list[StatementLine] = []

    for row in rows:
        acc_type = str(row["account_type"])
        dr = Decimal(str(row["total_debit"]))
        cr = Decimal(str(row["total_credit"]))
        if acc_type == "asset":
            assets.append(
                StatementLine(
                    account_code=str(row["account_code"]),
                    account_name=str(row["account_name"]),
                    account_type=acc_type,
                    balance=(dr - cr).quantize(ZERO),
                )
            )
        elif acc_type == "liability":
            liabilities.append(
                StatementLine(
                    account_code=str(row["account_code"]),
                    account_name=str(row["account_name"]),
                    account_type=acc_type,
                    balance=(cr - dr).quantize(ZERO),
                )
            )
        elif acc_type == "equity":
            equity.append(
                StatementLine(
                    account_code=str(row["account_code"]),
                    account_name=str(row["account_name"]),
                    account_type=acc_type,
                    balance=(cr - dr).quantize(ZERO),
                )
            )

    total_assets = sum((line.balance for line in assets), ZERO)
    total_liabilities = sum((line.balance for line in liabilities), ZERO)
    total_equity = sum((line.balance for line in equity), ZERO)
    total_l_and_e = total_liabilities + total_equity + pnl.net_income

    return BalanceSheetReport(
        asset_lines=assets,
        liability_lines=liabilities,
        equity_lines=equity,
        total_assets=total_assets,
        total_liabilities=total_liabilities,
        total_equity=total_equity,
        current_net_income=pnl.net_income,
        total_liabilities_and_equity=total_l_and_e,
        is_balanced=total_assets == total_l_and_e,
        generated_at=datetime.now(UTC),
    )


def render_pnl_csv(report: ProfitAndLossReport) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Section", "Account Code", "Account Name", "Balance"])
    for line in report.revenue_lines:
        writer.writerow(["Revenue", line.account_code, line.account_name, f"{line.balance:.2f}"])
    writer.writerow(["Total Revenue", "", "", f"{report.total_revenue:.2f}"])
    for line in report.expense_lines:
        writer.writerow(["Expense", line.account_code, line.account_name, f"{line.balance:.2f}"])
    writer.writerow(["Total Expenses", "", "", f"{report.total_expenses:.2f}"])
    writer.writerow(["Net Income", "", "", f"{report.net_income:.2f}"])
    return buf.getvalue()


def render_balance_sheet_csv(report: BalanceSheetReport) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Section", "Account Code", "Account Name", "Balance"])
    for line in report.asset_lines:
        writer.writerow(["Asset", line.account_code, line.account_name, f"{line.balance:.2f}"])
    writer.writerow(["Total Assets", "", "", f"{report.total_assets:.2f}"])
    for line in report.liability_lines:
        writer.writerow(["Liability", line.account_code, line.account_name, f"{line.balance:.2f}"])
    writer.writerow(["Total Liabilities", "", "", f"{report.total_liabilities:.2f}"])
    for line in report.equity_lines:
        writer.writerow(["Equity", line.account_code, line.account_name, f"{line.balance:.2f}"])
    writer.writerow(["Current Net Income", "", "", f"{report.current_net_income:.2f}"])
    writer.writerow(
        ["Total Liabilities + Equity", "", "", f"{report.total_liabilities_and_equity:.2f}"]
    )
    return buf.getvalue()


def compress_statements_zstd(payload: dict[str, Any]) -> bytes:
    """Serialize financial statements package and compress with Python 3.14 stdlib Zstd."""
    lines = [
        json.dumps({"section": key, "data": val}, default=str, separators=(",", ":"))
        for key, val in payload.items()
    ]
    raw = ("\n".join(lines) + "\n").encode("utf-8")
    return zstd.compress(raw)


def decompress_statements_zstd(blob: bytes) -> dict[str, Any]:
    raw = zstd.decompress(blob).decode("utf-8").strip()
    if not raw:
        return {}
    result: dict[str, Any] = {}
    for line in raw.splitlines():
        parsed = json.loads(line)
        result[parsed["section"]] = parsed["data"]
    return result


class ReportingService:
    """Pure CQRS read-model service fed exclusively by `accounting.journal.posted`."""

    def __init__(self) -> None:
        self._repo = ReportingRepository()

    async def ingest_journal_posted(self, event: DomainEvent) -> bool:
        """Idempotently ingest a posted journal event and update running GL balances."""
        p = event.payload
        lines = list(p.get("lines") or [])
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        is_new = await self._repo.record_journal_event_if_new(
            event_id=event.event_id,
            tenant_id=tenant_id,
            entry_number=str(p.get("entry_number", "")),
            entry_date=str(p.get("entry_date", "")),
            description=str(p.get("description", "")),
            total_debit=str(p.get("total_debit", "0.00")),
            total_credit=str(p.get("total_credit", "0.00")),
            lines=lines,
        )
        if not is_new:
            return False

        for line in lines:
            dr = Decimal(str(line.get("debit", "0.00")))
            cr = Decimal(str(line.get("credit", "0.00")))
            await self._repo.apply_line_delta(
                tenant_id=tenant_id,
                account_code=str(line["account_code"]),
                account_name=str(line.get("account_name", line["account_code"])),
                account_type=str(line.get("account_type", "asset")),
                debit_delta=dr,
                credit_delta=cr,
                event_id=event.event_id,
            )
        return True

    async def _raw_balances(self, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
        docs = await self._repo.list_account_balances(tenant_id)
        return [
            {
                "account_code": d.account_code,
                "account_name": d.account_name,
                "account_type": d.account_type,
                "total_debit": d.total_debit,
                "total_credit": d.total_credit,
            }
            for d in docs
        ]

    async def get_pnl(self, tenant_id: uuid.UUID) -> ProfitAndLossReport:
        return _build_pnl_from_balances(await self._raw_balances(tenant_id))

    async def get_balance_sheet(self, tenant_id: uuid.UUID) -> BalanceSheetReport:
        return _build_balance_sheet_from_balances(await self._raw_balances(tenant_id))

    async def get_cash_flow(
        self, tenant_id: uuid.UUID, *, cash_account_code: str = "1000"
    ) -> CashFlowReport:
        events = await self._repo.list_journal_events(tenant_id, limit=500)
        items: list[CashFlowItem] = []
        inflows = ZERO
        outflows = ZERO

        for ev in events:
            for line in ev.lines:
                if str(line.get("account_code")) != cash_account_code:
                    continue
                dr = Decimal(str(line.get("debit", "0.00"))).quantize(ZERO)
                cr = Decimal(str(line.get("credit", "0.00"))).quantize(ZERO)
                if dr > 0:
                    inflows += dr
                    items.append(
                        CashFlowItem(
                            entry_number=ev.entry_number,
                            entry_date=ev.entry_date,
                            description=ev.description,
                            direction="inflow",
                            amount=dr,
                        )
                    )
                if cr > 0:
                    outflows += cr
                    items.append(
                        CashFlowItem(
                            entry_number=ev.entry_number,
                            entry_date=ev.entry_date,
                            description=ev.description,
                            direction="outflow",
                            amount=cr,
                        )
                    )

        net_change = inflows - outflows
        return CashFlowReport(
            cash_account_code=cash_account_code,
            total_inflows=inflows,
            total_outflows=outflows,
            net_cash_change=net_change,
            ending_cash_balance=net_change,
            items=items,
            generated_at=datetime.now(UTC),
        )

    async def list_journal_feed(
        self, tenant_id: uuid.UUID, *, limit: int = 100
    ) -> list[JournalFeedItem]:
        events = await self._repo.list_journal_events(tenant_id, limit=limit)
        return [
            JournalFeedItem(
                event_id=e.event_id,
                entry_number=e.entry_number,
                entry_date=e.entry_date,
                description=e.description,
                total_debit=e.total_debit,
                total_credit=e.total_credit,
                lines=e.lines,
                recorded_at=e.recorded_at,
            )
            for e in events
        ]

    async def export_statements_zstd(self, tenant_id: uuid.UUID) -> bytes:
        pnl = await self.get_pnl(tenant_id)
        bs = await self.get_balance_sheet(tenant_id)
        cf = await self.get_cash_flow(tenant_id)
        return compress_statements_zstd(
            {
                "profit_and_loss": pnl.model_dump(mode="json"),
                "balance_sheet": bs.model_dump(mode="json"),
                "cash_flow": cf.model_dump(mode="json"),
            }
        )
