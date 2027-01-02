"""FastAPI router for the expenses module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.expenses.schemas import (
    CategoryCreate,
    CategoryRead,
    ExpenseCreate,
    ExpensePayInput,
    ExpenseRead,
    ExpenseRejectInput,
    ExpenseSummaryRead,
    ExpenseVendorOption,
)
from modules.expenses.services import ExpensesService

router = APIRouter(prefix="/api/expenses", tags=["expenses"])

ExpReadUser = Annotated[AuthenticatedUser, Depends(require_api_permission("expenses:expense:read"))]
ExpWriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("expenses:expense:write"))
]
ExpApproveUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("expenses:expense:approve"))
]
ExpPayUser = Annotated[AuthenticatedUser, Depends(require_api_permission("expenses:expense:pay"))]
CatWriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("expenses:category:write"))
]


@router.get("/categories", response_model=list[CategoryRead])
async def list_categories(user: ExpReadUser) -> list[CategoryRead]:
    return await ExpensesService(get_postgres_manager()).list_categories(user.tenant_id)


@router.post("/categories", response_model=CategoryRead, status_code=status.HTTP_201_CREATED)
async def create_category(payload: CategoryCreate, user: CatWriteUser) -> CategoryRead:
    service = ExpensesService(get_postgres_manager())
    try:
        return await service.create_category(tenant_id=user.tenant_id, data=payload)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Category code '{payload.code}' already exists.",
        ) from exc


@router.post("/categories/seed")
async def seed_categories(user: CatWriteUser) -> dict[str, int]:
    created = await ExpensesService(get_postgres_manager()).ensure_default_categories(
        user.tenant_id
    )
    return {"created": created}


@router.get("", response_model=list[ExpenseRead])
async def list_expenses(
    user: ExpReadUser,
    expense_status: str | None = Query(default=None, alias="status"),
) -> list[ExpenseRead]:
    return await ExpensesService(get_postgres_manager()).list_expenses(
        user.tenant_id, status=expense_status
    )


@router.post("", response_model=ExpenseRead, status_code=status.HTTP_201_CREATED)
async def create_expense(payload: ExpenseCreate, user: ExpWriteUser) -> ExpenseRead:
    service = ExpensesService(get_postgres_manager())
    try:
        return await service.create_expense(tenant_id=user.tenant_id, data=payload, actor=user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Expense '{payload.expense_number}' already exists.",
        ) from exc


@router.post("/{expense_id}/submit", response_model=ExpenseRead)
async def submit_expense(expense_id: uuid.UUID, user: ExpWriteUser) -> ExpenseRead:
    service = ExpensesService(get_postgres_manager())
    try:
        return await service.submit_expense(
            tenant_id=user.tenant_id, expense_id=expense_id, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{expense_id}/approve", response_model=ExpenseRead)
async def approve_expense(expense_id: uuid.UUID, user: ExpApproveUser) -> ExpenseRead:
    service = ExpensesService(get_postgres_manager())
    try:
        return await service.approve_expense(
            tenant_id=user.tenant_id, expense_id=expense_id, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{expense_id}/reject", response_model=ExpenseRead)
async def reject_expense(
    expense_id: uuid.UUID,
    payload: ExpenseRejectInput,
    user: ExpApproveUser,
) -> ExpenseRead:
    service = ExpensesService(get_postgres_manager())
    try:
        return await service.reject_expense(
            tenant_id=user.tenant_id, expense_id=expense_id, data=payload, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{expense_id}/pay", response_model=ExpenseRead)
async def pay_expense(
    expense_id: uuid.UUID,
    payload: ExpensePayInput,
    user: ExpPayUser,
) -> ExpenseRead:
    service = ExpensesService(get_postgres_manager())
    try:
        return await service.pay_expense(
            tenant_id=user.tenant_id, expense_id=expense_id, data=payload, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/summary", response_model=ExpenseSummaryRead)
async def expense_summary(user: ExpReadUser) -> ExpenseSummaryRead:
    return await ExpensesService(get_postgres_manager()).get_summary(user.tenant_id)


@router.get("/projections/vendors", response_model=list[ExpenseVendorOption])
async def synced_vendors(user: ExpReadUser) -> list[ExpenseVendorOption]:
    return await ExpensesService(get_postgres_manager()).list_vendor_options(user.tenant_id)


def register_routes(app: FastAPI) -> None:
    """Mount expenses REST routes on the host FastAPI application."""
    app.include_router(router)
