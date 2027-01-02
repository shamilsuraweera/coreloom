"""Create cb_credit_bills table.

Revision ID: 0009_credit_bills_module
Revises: 0008_purchasing_module
Create Date: 2027-01-02 18:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0009_credit_bills_module"
down_revision: str | Sequence[str] | None = "0008_purchasing_module"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the cb_credit_bills table."""
    op.create_table(
        "cb_credit_bills",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("credit_number", sa.String(length=64), nullable=False),
        sa.Column("bill_type", sa.String(length=24), nullable=False),
        sa.Column("partner_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("partner_code", sa.String(length=64), nullable=True),
        sa.Column("partner_name", sa.String(length=180), nullable=False),
        sa.Column("reference_doc", sa.String(length=120), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=False),
        sa.Column("bill_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refunded_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("amount > 0", name=op.f("ck_cb_credit_bills_positive_amount")),
        sa.CheckConstraint("tax_amount >= 0", name=op.f("ck_cb_credit_bills_non_negative_tax")),
        sa.CheckConstraint("total_amount > 0", name=op.f("ck_cb_credit_bills_positive_total")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_cb_credit_bills_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cb_credit_bills")),
        sa.UniqueConstraint("tenant_id", "credit_number", name="uq_cb_bills_tenant_number"),
    )
    op.create_index(
        op.f("ix_cb_credit_bills_bill_date"), "cb_credit_bills", ["bill_date"], unique=False
    )
    op.create_index(
        op.f("ix_cb_credit_bills_partner_id"), "cb_credit_bills", ["partner_id"], unique=False
    )
    op.create_index(
        op.f("ix_cb_credit_bills_reference_doc"),
        "cb_credit_bills",
        ["reference_doc"],
        unique=False,
    )
    op.create_index(op.f("ix_cb_credit_bills_status"), "cb_credit_bills", ["status"], unique=False)
    op.create_index(
        op.f("ix_cb_credit_bills_tenant_id"), "cb_credit_bills", ["tenant_id"], unique=False
    )


def downgrade() -> None:
    """Drop the cb_credit_bills table."""
    op.drop_index(op.f("ix_cb_credit_bills_tenant_id"), table_name="cb_credit_bills")
    op.drop_index(op.f("ix_cb_credit_bills_status"), table_name="cb_credit_bills")
    op.drop_index(op.f("ix_cb_credit_bills_reference_doc"), table_name="cb_credit_bills")
    op.drop_index(op.f("ix_cb_credit_bills_partner_id"), table_name="cb_credit_bills")
    op.drop_index(op.f("ix_cb_credit_bills_bill_date"), table_name="cb_credit_bills")
    op.drop_table("cb_credit_bills")
