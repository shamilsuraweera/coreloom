"""SQLAlchemy models owned exclusively by the crm module."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin


class CrmLead(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Sales lead / opportunity record (links to master_data partner by UUID only)."""

    __tablename__ = "crm_leads"
    __table_args__ = (
        UniqueConstraint("tenant_id", "lead_number", name="uq_crm_leads_tenant_number"),
        CheckConstraint("expected_value >= 0", name="non_negative_value"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    lead_number: Mapped[str] = mapped_column(String(64), nullable=False)
    company_name: Mapped[str] = mapped_column(String(180), nullable=False)
    contact_name: Mapped[str] = mapped_column(String(160), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="website", nullable=False)
    stage: Mapped[str] = mapped_column(String(24), default="new", nullable=False, index=True)
    expected_value: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    partner_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True, index=True
    )
    partner_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
