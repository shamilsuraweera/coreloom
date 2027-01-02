"""SQLAlchemy models owned exclusively by the credit_bills module."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin


class CreditBill(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Vendor credit bill (AP reduction) or customer credit note (AR reduction)."""

    __tablename__ = "cb_credit_bills"
    __table_args__ = (
        UniqueConstraint("tenant_id", "credit_number", name="uq_cb_bills_tenant_number"),
        CheckConstraint("amount > 0", name="positive_amount"),
        CheckConstraint("tax_amount >= 0", name="non_negative_tax"),
        CheckConstraint("total_amount > 0", name="positive_total"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credit_number: Mapped[str] = mapped_column(String(64), nullable=False)
    bill_type: Mapped[str] = mapped_column(String(24), default="vendor_credit", nullable=False)
    partner_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True, index=True
    )
    partner_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    partner_name: Mapped[str] = mapped_column(String(180), default="", nullable=False)
    reference_doc: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    bill_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False, index=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
