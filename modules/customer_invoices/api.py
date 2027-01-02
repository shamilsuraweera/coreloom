"""FastAPI router for the customer_invoices module."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import IntegrityError

from core.api_deps import require_api_permission
from core.auth import AuthenticatedUser
from core.database import get_postgres_manager
from modules.customer_invoices.schemas import (
    CustomerInvoiceCreate,
    CustomerInvoiceCustomerOption,
    CustomerInvoicePaymentInput,
    CustomerInvoicePaymentRead,
    CustomerInvoiceRead,
)
from modules.customer_invoices.services import CustomerInvoicesService

router = APIRouter(prefix="/api/customer-invoices", tags=["customer_invoices"])

ReadUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("customer_invoices:invoice:read"))
]
WriteUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("customer_invoices:invoice:write"))
]
PostUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("customer_invoices:invoice:post"))
]
PayUser = Annotated[
    AuthenticatedUser, Depends(require_api_permission("customer_invoices:invoice:pay"))
]


@router.get("", response_model=list[CustomerInvoiceRead])
async def list_invoices(user: ReadUser) -> list[CustomerInvoiceRead]:
    return await CustomerInvoicesService(get_postgres_manager()).list_invoices(user.tenant_id)


@router.post("", response_model=CustomerInvoiceRead, status_code=status.HTTP_201_CREATED)
async def create_invoice(payload: CustomerInvoiceCreate, user: WriteUser) -> CustomerInvoiceRead:
    service = CustomerInvoicesService(get_postgres_manager())
    try:
        return await service.create_invoice(tenant_id=user.tenant_id, data=payload, actor=user)
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invoice '{payload.invoice_number}' already exists.",
        ) from exc


@router.post("/{invoice_id}/post", response_model=CustomerInvoiceRead)
async def post_invoice(invoice_id: uuid.UUID, user: PostUser) -> CustomerInvoiceRead:
    service = CustomerInvoicesService(get_postgres_manager())
    try:
        return await service.post_invoice(
            tenant_id=user.tenant_id, invoice_id=invoice_id, actor=user
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{invoice_id}/payments")
async def record_payment(
    invoice_id: uuid.UUID,
    payload: CustomerInvoicePaymentInput,
    user: PayUser,
) -> dict[str, object]:
    service = CustomerInvoicesService(get_postgres_manager())
    try:
        invoice, payment = await service.record_payment(
            tenant_id=user.tenant_id, invoice_id=invoice_id, data=payload, actor=user
        )
        return {
            "invoice": invoice.model_dump(mode="json"),
            "payment": payment.model_dump(mode="json"),
        }
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/payments", response_model=list[CustomerInvoicePaymentRead])
async def list_payments(user: ReadUser) -> list[CustomerInvoicePaymentRead]:
    return await CustomerInvoicesService(get_postgres_manager()).list_payments(user.tenant_id)


@router.get("/projections/customers", response_model=list[CustomerInvoiceCustomerOption])
async def synced_customers(user: ReadUser) -> list[CustomerInvoiceCustomerOption]:
    return await CustomerInvoicesService(get_postgres_manager()).list_customers(user.tenant_id)


def register_routes(app: FastAPI) -> None:
    """Mount customer_invoices REST routes on the host FastAPI application."""
    app.include_router(router)
