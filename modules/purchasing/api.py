"""FastAPI router for the purchasing module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.purchasing.schemas import (
    PurchaseItemOption,
    PurchaseOrderCreate,
    PurchaseOrderRead,
    PurchaseVendorOption,
)
from modules.purchasing.services import PurchasingService

router = APIRouter(prefix="/api/purchasing", tags=["purchasing"])

PoReadUser = Annotated[AuthenticatedUser, Depends(require_api_permission("purchasing:order:read"))]
PoWriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("purchasing:order:write"))
]
PoReceiveUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("purchasing:order:receive"))
]
PoBillUser = Annotated[AuthenticatedUser, Depends(require_api_permission("purchasing:order:bill"))]
PoPayUser = Annotated[AuthenticatedUser, Depends(require_api_permission("purchasing:order:pay"))]


@router.get("/orders", response_model=list[PurchaseOrderRead])
async def list_orders(user: PoReadUser) -> list[PurchaseOrderRead]:
    return await PurchasingService(get_postgres_manager()).list_orders(user.tenant_id)


@router.post("/orders", response_model=PurchaseOrderRead, status_code=status.HTTP_201_CREATED)
async def create_order(payload: PurchaseOrderCreate, user: PoWriteUser) -> PurchaseOrderRead:
    service = PurchasingService(get_postgres_manager())
    try:
        return await service.create_order(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"PO number '{payload.po_number}' already exists.",
        ) from exc


@router.post("/orders/{order_id}/receive", response_model=PurchaseOrderRead)
async def receive_order(order_id: uuid.UUID, user: PoReceiveUser) -> PurchaseOrderRead:
    service = PurchasingService(get_postgres_manager())
    try:
        return await service.receive_order(tenant_id=user.tenant_id, order_id=order_id, actor=user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/orders/{order_id}/bill", response_model=PurchaseOrderRead)
async def bill_order(order_id: uuid.UUID, user: PoBillUser) -> PurchaseOrderRead:
    service = PurchasingService(get_postgres_manager())
    try:
        return await service.bill_order(tenant_id=user.tenant_id, order_id=order_id, actor=user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/orders/{order_id}/pay", response_model=PurchaseOrderRead)
async def pay_order(order_id: uuid.UUID, user: PoPayUser) -> PurchaseOrderRead:
    service = PurchasingService(get_postgres_manager())
    try:
        return await service.pay_order(tenant_id=user.tenant_id, order_id=order_id, actor=user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/projections/items", response_model=list[PurchaseItemOption])
async def synced_items(user: PoReadUser) -> list[PurchaseItemOption]:
    return await PurchasingService(get_postgres_manager()).list_item_options(user.tenant_id)


@router.get("/projections/vendors", response_model=list[PurchaseVendorOption])
async def synced_vendors(user: PoReadUser) -> list[PurchaseVendorOption]:
    return await PurchasingService(get_postgres_manager()).list_vendor_options(user.tenant_id)


@router.get("/alerts")
async def reorder_alerts(
    user: PoReadUser, include_resolved: bool = False
) -> list[dict[str, object]]:
    return await PurchasingService(get_postgres_manager()).list_reorder_alerts(
        user.tenant_id, include_resolved=include_resolved
    )


def register_routes(app: FastAPI) -> None:
    """Mount purchasing REST routes on the host FastAPI application."""
    app.include_router(router)
