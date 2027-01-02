"""SQLAlchemy models owned exclusively by the customer_invoices module."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin


class CustomerInvoice(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Unified AR customer invoice (standalone or auto-synced from sales)."""

    __tablename__ = "ci_customer_invoices"
    __table_args__ = (
        UniqueConstraint("tenant_id", "invoice_number", name="uq_ci_invoices_tenant_number"),
        CheckConstraint("total_amount > 0", name="positive_total"),
        CheckConstraint("amount_paid >= 0", name="non_negative_paid"),
        CheckConstraint("credited_amount >= 0", name="non_negative_credited"),
        CheckConstraint("balance_due >= 0", name="non_negative_balance"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    invoice_number: Mapped[str] = mapped_column(String(64), nullable=False)
    source_type: Mapped[str] = mapped_column(String(24), default="standalone", nullable=False)
    reference_doc: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True, index=True
    )
    customer_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    customer_name: Mapped[str] = mapped_column(String(180), default="", nullable=False)
    revenue_account_code: Mapped[str] = mapped_column(String(32), default="4000", nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    due_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    amount_paid: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    credited_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    balance_due: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)

    payments: Mapped[list[CustomerInvoicePayment]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
    )


class CustomerInvoicePayment(UUID7PrimaryKeyMixin, Base):
    """Partial or full customer receipt applied against an invoice."""

    __tablename__ = "ci_invoice_payments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "payment_number", name="uq_ci_payments_tenant_number"),
        CheckConstraint("amount > 0", name="positive_payment_amount"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ci_customer_invoices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    payment_number: Mapped[str] = mapped_column(String(80), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(32), default="bank_transfer", nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    reference: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)

    invoice: Mapped[CustomerInvoice] = relationship(back_populates="payments", lazy="selectin")
