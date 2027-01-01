"""FastAPI router for the master_data module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.master_data.schemas import ItemCreate, ItemRead, PartnerCreate, PartnerRead
from modules.master_data.services import MasterDataService

router = APIRouter(prefix="/api/master-data", tags=["master_data"])

ItemReadUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("master_data:item:read"))
]
ItemWriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("master_data:item:write"))
]
PartnerReadUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("master_data:partner:read"))
]
PartnerWriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("master_data:partner:write"))
]


@router.get("/items", response_model=list[ItemRead])
async def list_items(user: ItemReadUser) -> list[ItemRead]:
    service = MasterDataService(get_postgres_manager())
    return await service.list_items(user.tenant_id)


@router.post("/items", response_model=ItemRead, status_code=status.HTTP_201_CREATED)
async def create_item(payload: ItemCreate, user: ItemWriteUser) -> ItemRead:
    service = MasterDataService(get_postgres_manager())
    try:
        return await service.create_item(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Item SKU '{payload.sku}' already exists.",
        ) from exc


@router.get("/partners", response_model=list[PartnerRead])
async def list_partners(user: PartnerReadUser) -> list[PartnerRead]:
    service = MasterDataService(get_postgres_manager())
    return await service.list_partners(user.tenant_id)


@router.post("/partners", response_model=PartnerRead, status_code=status.HTTP_201_CREATED)
async def create_partner(payload: PartnerCreate, user: PartnerWriteUser) -> PartnerRead:
    service = MasterDataService(get_postgres_manager())
    try:
        return await service.create_partner(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Partner code '{payload.code}' already exists.",
        ) from exc


def register_routes(app: FastAPI) -> None:
    """Mount master_data REST routes on the host FastAPI application."""
    app.include_router(router)
