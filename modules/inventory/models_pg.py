"""SQLAlchemy models owned exclusively by the inventory module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin


class StockItem(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """ACID stock balance per tracked SKU (references master_data item by UUID only)."""

    __tablename__ = "inv_stock_balances"
    __table_args__ = (
        UniqueConstraint("tenant_id", "item_id", name="uq_inv_stock_tenant_item"),
        UniqueConstraint("tenant_id", "sku", name="uq_inv_stock_tenant_sku"),
        CheckConstraint("reorder_level >= 0", name="non_negative_reorder_level"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    item_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    unit_of_measure: Mapped[str] = mapped_column(String(32), default="unit", nullable=False)
    on_hand: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    reorder_level: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )

    movements: Mapped[list[StockMovement]] = relationship(
        back_populates="stock_item",
        cascade="all, delete-orphan",
    )


class StockMovement(UUID7PrimaryKeyMixin, Base):
    """Immutable ledger entry explaining every change in stock balance."""

    __tablename__ = "inv_stock_movements"
    __table_args__ = (CheckConstraint("quantity_delta != 0", name="non_zero_delta"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stock_item_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("inv_stock_balances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    movement_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    quantity_delta: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    notes: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)

    stock_item: Mapped[StockItem] = relationship(back_populates="movements", lazy="selectin")
