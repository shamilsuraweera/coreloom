"""FastAPI router for the credit_bills module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.credit_bills.schemas import (
    CreditBillCreate,
    CreditBillRead,
    PartnerOptionRead,
    SourceDocOptionRead,
)
from modules.credit_bills.services import CreditBillsService

router = APIRouter(prefix="/api/credit-bills", tags=["credit_bills"])

ReadUser = Annotated[AuthenticatedUser, Depends(require_api_permission("credit_bills:bill:read"))]
WriteUser = Annotated[AuthenticatedUser, Depends(require_api_permission("credit_bills:bill:write"))]
IssueUser = Annotated[AuthenticatedUser, Depends(require_api_permission("credit_bills:bill:issue"))]
RefundUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("credit_bills:bill:refund"))
]


@router.get("", response_model=list[CreditBillRead])
async def list_bills(user: ReadUser) -> list[CreditBillRead]:
    return await CreditBillsService(get_postgres_manager()).list_bills(user.tenant_id)


@router.post("", response_model=CreditBillRead, status_code=status.HTTP_201_CREATED)
async def create_bill(payload: CreditBillCreate, user: WriteUser) -> CreditBillRead:
    service = CreditBillsService(get_postgres_manager())
    try:
        return await service.create_bill(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Credit bill '{payload.credit_number}' already exists.",
        ) from exc


@router.post("/{bill_id}/issue", response_model=CreditBillRead)
async def issue_bill(bill_id: uuid.UUID, user: IssueUser) -> CreditBillRead:
    service = CreditBillsService(get_postgres_manager())
    try:
        return await service.issue_bill(tenant_id=user.tenant_id, bill_id=bill_id, actor=user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{bill_id}/refund", response_model=CreditBillRead)
async def refund_bill(bill_id: uuid.UUID, user: RefundUser) -> CreditBillRead:
    service = CreditBillsService(get_postgres_manager())
    try:
        return await service.refund_bill(tenant_id=user.tenant_id, bill_id=bill_id, actor=user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/projections/partners", response_model=list[PartnerOptionRead])
async def synced_partners(user: ReadUser) -> list[PartnerOptionRead]:
    return await CreditBillsService(get_postgres_manager()).list_partners(user.tenant_id)


@router.get("/projections/sources", response_model=list[SourceDocOptionRead])
async def synced_sources(user: ReadUser) -> list[SourceDocOptionRead]:
    return await CreditBillsService(get_postgres_manager()).list_source_docs(user.tenant_id)


def register_routes(app: FastAPI) -> None:
    """Mount credit_bills REST routes on the host FastAPI application."""
    app.include_router(router)
