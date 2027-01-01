"""FastAPI router for the crm module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.crm.schemas import (
    ActivityCreate,
    ActivityEntryRead,
    CrmOrderProjectionRead,
    CrmPartnerProjectionRead,
    LeadCreate,
    LeadRead,
    LeadStageUpdate,
)
from modules.crm.services import CrmService

router = APIRouter(prefix="/api/crm", tags=["crm"])

LeadReadUser = Annotated[AuthenticatedUser, Depends(require_api_permission("crm:lead:read"))]
LeadWriteUser = Annotated[AuthenticatedUser, Depends(require_api_permission("crm:lead:write"))]
ActivityWriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("crm:activity:write"))
]


@router.get("/leads", response_model=list[LeadRead])
async def list_leads(user: LeadReadUser) -> list[LeadRead]:
    return await CrmService(get_postgres_manager()).list_leads(user.tenant_id)


@router.post("/leads", response_model=LeadRead, status_code=status.HTTP_201_CREATED)
async def create_lead(payload: LeadCreate, user: LeadWriteUser) -> LeadRead:
    service = CrmService(get_postgres_manager())
    try:
        return await service.create_lead(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Lead number '{payload.lead_number}' already exists.",
        ) from exc


@router.post("/leads/{lead_id}/stage", response_model=LeadRead)
async def update_lead_stage(
    lead_id: uuid.UUID,
    payload: LeadStageUpdate,
    user: LeadWriteUser,
) -> LeadRead:
    service = CrmService(get_postgres_manager())
    try:
        return await service.update_stage(
            tenant_id=user.tenant_id,
            lead_id=lead_id,
            data=payload,
            actor=user,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/leads/{lead_id}/timeline", response_model=list[ActivityEntryRead])
async def lead_timeline(lead_id: uuid.UUID, user: LeadReadUser) -> list[ActivityEntryRead]:
    service = CrmService(get_postgres_manager())
    try:
        return await service.get_timeline(user.tenant_id, lead_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/leads/{lead_id}/activities", response_model=list[ActivityEntryRead])
async def add_activity(
    lead_id: uuid.UUID,
    payload: ActivityCreate,
    user: ActivityWriteUser,
) -> list[ActivityEntryRead]:
    service = CrmService(get_postgres_manager())
    try:
        return await service.add_activity(
            tenant_id=user.tenant_id,
            lead_id=lead_id,
            data=payload,
            actor=user,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/projections/partners", response_model=list[CrmPartnerProjectionRead])
async def synced_partners(user: LeadReadUser) -> list[CrmPartnerProjectionRead]:
    return await CrmService(get_postgres_manager()).list_partner_projections(user.tenant_id)


@router.get("/projections/orders", response_model=list[CrmOrderProjectionRead])
async def synced_orders(user: LeadReadUser) -> list[CrmOrderProjectionRead]:
    return await CrmService(get_postgres_manager()).list_order_projections(user.tenant_id)


def register_routes(app: FastAPI) -> None:
    """Mount crm REST routes on the host FastAPI application."""
    app.include_router(router)
