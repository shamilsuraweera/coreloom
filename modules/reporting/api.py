"""FastAPI router for Financial Statements and CSV/Zstd exports."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Response

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from modules.reporting.schemas import (
    BalanceSheetReport,
    CashFlowReport,
    JournalFeedItem,
    ProfitAndLossReport,
)
from modules.reporting.services import (
    ReportingService,
    render_balance_sheet_csv,
    render_pnl_csv,
)

router = APIRouter(prefix="/api/reporting", tags=["reporting"])

ReadUser = Annotated[AuthenticatedUser, Depends(require_api_permission("reporting:statement:read"))]
ExportUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("reporting:statement:export"))
]


@router.get("/pnl", response_model=ProfitAndLossReport)
async def get_pnl(user: ReadUser) -> ProfitAndLossReport:
    return await ReportingService().get_pnl(user.tenant_id)


@router.get("/balance-sheet", response_model=BalanceSheetReport)
async def get_balance_sheet(user: ReadUser) -> BalanceSheetReport:
    return await ReportingService().get_balance_sheet(user.tenant_id)


@router.get("/cash-flow", response_model=CashFlowReport)
async def get_cash_flow(user: ReadUser) -> CashFlowReport:
    return await ReportingService().get_cash_flow(user.tenant_id)


@router.get("/journal-feed", response_model=list[JournalFeedItem])
async def journal_feed(user: ReadUser) -> list[JournalFeedItem]:
    return await ReportingService().list_journal_feed(user.tenant_id)


@router.get("/export/pnl.csv")
async def export_pnl_csv(user: ExportUser) -> Response:
    content = render_pnl_csv(await ReportingService().get_pnl(user.tenant_id))
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="coreloom-pnl.csv"'},
    )


@router.get("/export/balance-sheet.csv")
async def export_bs_csv(user: ExportUser) -> Response:
    content = render_balance_sheet_csv(await ReportingService().get_balance_sheet(user.tenant_id))
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="coreloom-balance-sheet.csv"'},
    )


@router.get("/export/statements.jsonl.zst")
async def export_zstd(user: ExportUser) -> Response:
    blob = await ReportingService().export_statements_zstd(user.tenant_id)
    return Response(
        content=blob,
        media_type="application/zstd",
        headers={"Content-Disposition": 'attachment; filename="coreloom-statements.jsonl.zst"'},
    )


def register_routes(app: FastAPI) -> None:
    """Mount reporting REST routes on the host FastAPI application."""
    app.include_router(router)
