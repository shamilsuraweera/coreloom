"""FastAPI router for the accounting module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.accounting.schemas import (
    AccountCreate,
    AccountRead,
    ItemProjectionRead,
    JournalEntryCreate,
    JournalEntryRead,
    PartnerProjectionRead,
    TrialBalanceRow,
)
from modules.accounting.services import AccountingService

router = APIRouter(prefix="/api/accounting", tags=["accounting"])

AccountReadUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("accounting:account:read"))
]
AccountWriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("accounting:account:write"))
]
JournalReadUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("accounting:journal:read"))
]
JournalPostUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("accounting:journal:post"))
]


@router.get("/accounts", response_model=list[AccountRead])
async def list_accounts(user: AccountReadUser) -> list[AccountRead]:
    return await AccountingService(get_postgres_manager()).list_accounts(user.tenant_id)


@router.post("/accounts", response_model=AccountRead, status_code=status.HTTP_201_CREATED)
async def create_account(payload: AccountCreate, user: AccountWriteUser) -> AccountRead:
    service = AccountingService(get_postgres_manager())
    try:
        return await service.create_account(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Account code '{payload.code}' already exists.",
        ) from exc


@router.get("/journals", response_model=list[JournalEntryRead])
async def list_journals(user: JournalReadUser) -> list[JournalEntryRead]:
    return await AccountingService(get_postgres_manager()).list_journal_entries(user.tenant_id)


@router.post("/journals", response_model=JournalEntryRead, status_code=status.HTTP_201_CREATED)
async def post_journal(payload: JournalEntryCreate, user: JournalPostUser) -> JournalEntryRead:
    service = AccountingService(get_postgres_manager())
    try:
        return await service.post_journal_entry(tenant_id=user.tenant_id, data=payload, actor=user)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Journal entry '{payload.entry_number}' already exists.",
        ) from exc


@router.get("/trial-balance", response_model=list[TrialBalanceRow])
async def trial_balance(user: JournalReadUser) -> list[TrialBalanceRow]:
    return await AccountingService(get_postgres_manager()).get_trial_balance(user.tenant_id)


@router.get("/projections/items", response_model=list[ItemProjectionRead])
async def item_projections(user: AccountReadUser) -> list[ItemProjectionRead]:
    return await AccountingService(get_postgres_manager()).list_item_projections(user.tenant_id)


@router.get("/projections/partners", response_model=list[PartnerProjectionRead])
async def partner_projections(user: AccountReadUser) -> list[PartnerProjectionRead]:
    return await AccountingService(get_postgres_manager()).list_partner_projections(user.tenant_id)


def register_routes(app: FastAPI) -> None:
    """Mount accounting REST routes on the host FastAPI application."""
    app.include_router(router)
