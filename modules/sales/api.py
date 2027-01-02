"""FastAPI router for the sales module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.sales.schemas import (
    OrderCreate,
    OrderRead,
    SalesCustomerOption,
    SalesItemOption,
)
from modules.sales.services import SalesService

router = APIRouter(prefix="/api/sales", tags=["sales"])

OrderReadUser = Annotated[AuthenticatedUser, Depends(require_api_permission("sales:order:read"))]
OrderWriteUser = Annotated[AuthenticatedUser, Depends(require_api_permission("sales:order:write"))]
OrderInvoiceUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("sales:order:invoice"))
]
OrderPayUser = Annotated[AuthenticatedUser, Depends(require_api_permission("sales:order:pay"))]


@router.get("/orders", response_model=list[OrderRead])
async def list_orders(user: OrderReadUser) -> list[OrderRead]:
    return await SalesService(get_postgres_manager()).list_orders(user.tenant_id)


@router.post("/orders", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def create_order(payload: OrderCreate, user: OrderWriteUser) -> OrderRead:
    service = SalesService(get_postgres_manager())
    try:
        return await service.create_order(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Order number '{payload.order_number}' already exists.",
        ) from exc


@router.post("/orders/{order_id}/invoice", response_model=OrderRead)
async def invoice_order(order_id: uuid.UUID, user: OrderInvoiceUser) -> OrderRead:
    service = SalesService(get_postgres_manager())
    try:
        return await service.invoice_order(
            tenant_id=user.tenant_id,
            order_id=order_id,
            actor=user,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/orders/{order_id}/pay", response_model=OrderRead)
async def pay_order(order_id: uuid.UUID, user: OrderPayUser) -> OrderRead:
    service = SalesService(get_postgres_manager())
    try:
        return await service.mark_order_paid(
            tenant_id=user.tenant_id,
            order_id=order_id,
            actor=user,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/projections/items", response_model=list[SalesItemOption])
async def synced_items(user: OrderReadUser) -> list[SalesItemOption]:
    return await SalesService(get_postgres_manager()).list_item_options(user.tenant_id)


@router.get("/projections/customers", response_model=list[SalesCustomerOption])
async def synced_customers(user: OrderReadUser) -> list[SalesCustomerOption]:
    return await SalesService(get_postgres_manager()).list_customer_options(user.tenant_id)


@router.get("/won-deals")
async def won_deals(user: OrderReadUser) -> list[dict[str, object]]:
    return await SalesService(get_postgres_manager()).list_won_deals(user.tenant_id)


def register_routes(app: FastAPI) -> None:
    """Mount sales REST routes on the host FastAPI application."""
    app.include_router(router)
