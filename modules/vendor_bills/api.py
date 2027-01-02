"""FastAPI router for the vendor_bills module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.vendor_bills.schemas import (
    VendorBillCreate,
    VendorBillPaymentInput,
    VendorBillPaymentRead,
    VendorBillRead,
    VendorBillVendorOption,
)
from modules.vendor_bills.services import VendorBillsService

router = APIRouter(prefix="/api/vendor-bills", tags=["vendor_bills"])

ReadUser = Annotated[AuthenticatedUser, Depends(require_api_permission("vendor_bills:bill:read"))]
WriteUser = Annotated[AuthenticatedUser, Depends(require_api_permission("vendor_bills:bill:write"))]
PostUser = Annotated[AuthenticatedUser, Depends(require_api_permission("vendor_bills:bill:post"))]
PayUser = Annotated[AuthenticatedUser, Depends(require_api_permission("vendor_bills:bill:pay"))]


@router.get("", response_model=list[VendorBillRead])
async def list_bills(user: ReadUser) -> list[VendorBillRead]:
    return await VendorBillsService(get_postgres_manager()).list_bills(user.tenant_id)


@router.post("", response_model=VendorBillRead, status_code=status.HTTP_201_CREATED)
async def create_bill(payload: VendorBillCreate, user: WriteUser) -> VendorBillRead:
    service = VendorBillsService(get_postgres_manager())
    try:
        return await service.create_bill(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Vendor bill '{payload.bill_number}' already exists.",
        ) from exc


@router.post("/{bill_id}/post", response_model=VendorBillRead)
async def post_bill(bill_id: uuid.UUID, user: PostUser) -> VendorBillRead:
    service = VendorBillsService(get_postgres_manager())
    try:
        return await service.post_bill(tenant_id=user.tenant_id, bill_id=bill_id, actor=user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{bill_id}/payments")
async def record_payment(
    bill_id: uuid.UUID,
    payload: VendorBillPaymentInput,
    user: PayUser,
) -> dict[str, object]:
    service = VendorBillsService(get_postgres_manager())
    try:
        bill, payment = await service.record_payment(
            tenant_id=user.tenant_id, bill_id=bill_id, data=payload, actor=user
        )
        return {"bill": bill.model_dump(mode="json"), "payment": payment.model_dump(mode="json")}
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/payments", response_model=list[VendorBillPaymentRead])
async def list_payments(user: ReadUser) -> list[VendorBillPaymentRead]:
    return await VendorBillsService(get_postgres_manager()).list_payments(user.tenant_id)


@router.get("/projections/vendors", response_model=list[VendorBillVendorOption])
async def synced_vendors(user: ReadUser) -> list[VendorBillVendorOption]:
    return await VendorBillsService(get_postgres_manager()).list_vendors(user.tenant_id)


def register_routes(app: FastAPI) -> None:
    """Mount vendor_bills REST routes on the host FastAPI application."""
    app.include_router(router)
