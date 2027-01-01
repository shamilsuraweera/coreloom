"""SQLAlchemy models owned exclusively by master_data."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin


class MasterItem(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Canonical transactional record for catalog items and services."""

    __tablename__ = "md_items"
    __table_args__ = (
        UniqueConstraint("tenant_id", "sku", name="uq_md_items_tenant_sku"),
        CheckConstraint("base_price >= 0", name="non_negative_price"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    item_type: Mapped[str] = mapped_column(String(24), default="product", nullable=False)
    unit_of_measure: Mapped[str] = mapped_column(String(32), default="unit", nullable=False)
    base_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class MasterPartner(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Canonical transactional record for customers, vendors, and dual partners."""

    __tablename__ = "md_partners"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_md_partners_tenant_code"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    partner_type: Mapped[str] = mapped_column(String(24), default="customer", nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tax_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
