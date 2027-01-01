"""FastAPI router for the inventory module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.inventory.schemas import (
    StockAdjustInput,
    StockItemRead,
    StockMovementRead,
    StockReceiveInput,
)
from modules.inventory.services import InventoryService

router = APIRouter(prefix="/api/inventory", tags=["inventory"])

StockReadUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("inventory:stock:read"))
]
StockWriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("inventory:stock:write"))
]


@router.get("/items", response_model=list[StockItemRead])
async def list_stock_items(user: StockReadUser) -> list[StockItemRead]:
    return await InventoryService(get_postgres_manager()).list_items(user.tenant_id)


@router.post("/items/{item_id}/receive", response_model=StockItemRead)
async def receive_stock(
    item_id: uuid.UUID,
    payload: StockReceiveInput,
    user: StockWriteUser,
) -> StockItemRead:
    service = InventoryService(get_postgres_manager())
    try:
        return await service.receive_stock(
            tenant_id=user.tenant_id,
            item_id=item_id,
            data=payload,
            actor=user,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/items/{item_id}/adjust", response_model=StockItemRead)
async def adjust_stock(
    item_id: uuid.UUID,
    payload: StockAdjustInput,
    user: StockWriteUser,
) -> StockItemRead:
    service = InventoryService(get_postgres_manager())
    try:
        return await service.adjust_stock(
            tenant_id=user.tenant_id,
            item_id=item_id,
            data=payload,
            actor=user,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/movements", response_model=list[StockMovementRead])
async def list_movements(user: StockReadUser) -> list[StockMovementRead]:
    return await InventoryService(get_postgres_manager()).list_movements(user.tenant_id)


def register_routes(app: FastAPI) -> None:
    """Mount inventory REST routes on the host FastAPI application."""
    app.include_router(router)
