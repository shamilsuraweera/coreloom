"""FastAPI router for the banking module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.banking.schemas import (
    AutoMatchResult,
    BankAccountCreate,
    BankAccountRead,
    BankAdjustmentCreate,
    BankLedgerMovementRead,
    BankReconciliationSummary,
    BankStatementLineRead,
    MatchPairRequest,
    MatchSuggestion,
    ReconciliationSessionCreate,
    ReconciliationSessionRead,
    StatementCsvImportRequest,
    StatementImportResult,
)
from modules.banking.services import BankingService, compute_match_suggestions

router = APIRouter(prefix="/api/banking", tags=["banking"])

ReadUser = Annotated[AuthenticatedUser, Depends(require_api_permission("banking:account:read"))]
WriteUser = Annotated[AuthenticatedUser, Depends(require_api_permission("banking:account:write"))]
ImportUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("banking:statement:import"))
]
ReconcileUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("banking:reconciliation:reconcile"))
]


@router.get("/accounts", response_model=list[BankAccountRead])
async def list_accounts(user: ReadUser) -> list[BankAccountRead]:
    return await BankingService(get_postgres_manager()).list_accounts(user.tenant_id)


@router.post("/accounts", response_model=BankAccountRead, status_code=status.HTTP_201_CREATED)
async def create_account(payload: BankAccountCreate, user: WriteUser) -> BankAccountRead:
    try:
        return await BankingService(get_postgres_manager()).create_account(
            tenant_id=user.tenant_id, data=payload, actor=user
        )
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Bank account '{payload.account_code}' already exists.",
        ) from exc


@router.post("/accounts/{account_id}/statements/import", response_model=StatementImportResult)
async def import_csv(
    account_id: uuid.UUID, payload: StatementCsvImportRequest, user: ImportUser
) -> StatementImportResult:
    try:
        return await BankingService(get_postgres_manager()).import_statement_csv(
            tenant_id=user.tenant_id,
            bank_account_id=account_id,
            filename=payload.filename,
            csv_content=payload.csv_content,
            actor=user,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/accounts/{account_id}/statements", response_model=list[BankStatementLineRead])
async def list_statements(account_id: uuid.UUID, user: ReadUser) -> list[BankStatementLineRead]:
    return await BankingService(get_postgres_manager()).list_statement_lines(
        user.tenant_id, account_id
    )


@router.get("/ledger-movements", response_model=list[BankLedgerMovementRead])
async def list_ledger_movements(
    user: ReadUser, gl_account_code: str = "1000"
) -> list[BankLedgerMovementRead]:
    return await BankingService(get_postgres_manager()).list_ledger_movements(
        user.tenant_id, gl_account_code
    )


@router.get("/accounts/{account_id}/suggestions", response_model=list[MatchSuggestion])
async def match_suggestions(account_id: uuid.UUID, user: ReadUser) -> list[MatchSuggestion]:
    svc = BankingService(get_postgres_manager())
    try:
        acc = await svc.get_account(user.tenant_id, account_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    lines = await svc.list_statement_lines(user.tenant_id, account_id)
    movs = await svc.list_ledger_movements(user.tenant_id, acc.gl_account_code)
    return compute_match_suggestions(lines, movs)


@router.post("/accounts/{account_id}/auto-match", response_model=AutoMatchResult)
async def auto_match(account_id: uuid.UUID, user: ReconcileUser) -> AutoMatchResult:
    try:
        return await BankingService(get_postgres_manager()).auto_match(
            tenant_id=user.tenant_id, bank_account_id=account_id, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/match")
async def match_pair(payload: MatchPairRequest, user: ReconcileUser) -> dict[str, object]:
    try:
        line, mov = await BankingService(get_postgres_manager()).match_pair(
            tenant_id=user.tenant_id, pair=payload, actor=user
        )
        return {
            "statement_line": line.model_dump(mode="json"),
            "ledger_movement": mov.model_dump(mode="json"),
        }
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/statements/{line_id}/unmatch", response_model=BankStatementLineRead)
async def unmatch_line(line_id: uuid.UUID, user: ReconcileUser) -> BankStatementLineRead:
    try:
        return await BankingService(get_postgres_manager()).unmatch_line(
            tenant_id=user.tenant_id, statement_line_id=line_id, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/adjustments", response_model=BankStatementLineRead)
async def post_adjustment(
    payload: BankAdjustmentCreate, user: ReconcileUser
) -> BankStatementLineRead:
    try:
        return await BankingService(get_postgres_manager()).post_adjustment_from_line(
            tenant_id=user.tenant_id, data=payload, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/accounts/{account_id}/summary", response_model=BankReconciliationSummary)
async def reconciliation_summary(
    account_id: uuid.UUID, user: ReadUser
) -> BankReconciliationSummary:
    try:
        return await BankingService(get_postgres_manager()).get_reconciliation_summary(
            user.tenant_id, account_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/accounts/{account_id}/sessions",
    response_model=ReconciliationSessionRead,
    status_code=status.HTTP_201_CREATED,
)
async def close_session(
    account_id: uuid.UUID, payload: ReconciliationSessionCreate, user: ReconcileUser
) -> ReconciliationSessionRead:
    try:
        return await BankingService(get_postgres_manager()).close_reconciliation_session(
            tenant_id=user.tenant_id, bank_account_id=account_id, data=payload, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/accounts/{account_id}/sessions", response_model=list[ReconciliationSessionRead])
async def list_sessions(account_id: uuid.UUID, user: ReadUser) -> list[ReconciliationSessionRead]:
    return await BankingService(get_postgres_manager()).list_sessions(user.tenant_id, account_id)


def register_routes(app: FastAPI) -> None:
    """Mount banking REST routes on the host FastAPI application."""
    app.include_router(router)
