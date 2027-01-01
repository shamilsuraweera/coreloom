"""Create crm_leads table.

Revision ID: 0005_crm_module
Revises: 0004_sales_module
Create Date: 2027-01-01 19:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0005_crm_module"
down_revision: str | Sequence[str] | None = "0004_sales_module"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the crm_leads table."""
    op.create_table(
        "crm_leads",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("lead_number", sa.String(length=64), nullable=False),
        sa.Column("company_name", sa.String(length=180), nullable=False),
        sa.Column("contact_name", sa.String(length=160), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("stage", sa.String(length=24), nullable=False),
        sa.Column("expected_value", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("partner_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("partner_code", sa.String(length=64), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("expected_value >= 0", name=op.f("ck_crm_leads_non_negative_value")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_crm_leads_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crm_leads")),
        sa.UniqueConstraint("tenant_id", "lead_number", name="uq_crm_leads_tenant_number"),
    )
    op.create_index(op.f("ix_crm_leads_partner_id"), "crm_leads", ["partner_id"], unique=False)
    op.create_index(op.f("ix_crm_leads_stage"), "crm_leads", ["stage"], unique=False)
    op.create_index(op.f("ix_crm_leads_tenant_id"), "crm_leads", ["tenant_id"], unique=False)


def downgrade() -> None:
    """Drop the crm_leads table."""
    op.drop_index(op.f("ix_crm_leads_tenant_id"), table_name="crm_leads")
    op.drop_index(op.f("ix_crm_leads_stage"), table_name="crm_leads")
    op.drop_index(op.f("ix_crm_leads_partner_id"), table_name="crm_leads")
    op.drop_table("crm_leads")
