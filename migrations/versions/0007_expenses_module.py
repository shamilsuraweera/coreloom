"""Create exp_categories and exp_expenses tables.

Revision ID: 0007_expenses_module
Revises: 0006_inventory_module
Create Date: 2027-01-02 18:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0007_expenses_module"
down_revision: str | Sequence[str] | None = "0006_inventory_module"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create exp_categories and exp_expenses tables."""
    op.create_table(
        "exp_categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("gl_account_code", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_exp_categories_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exp_categories")),
        sa.UniqueConstraint("tenant_id", "code", name="uq_exp_categories_tenant_code"),
    )
    op.create_index(
        op.f("ix_exp_categories_tenant_id"), "exp_categories", ["tenant_id"], unique=False
    )

    op.create_table(
        "exp_expenses",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("expense_number", sa.String(length=64), nullable=False),
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("vendor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("vendor_code", sa.String(length=64), nullable=True),
        sa.Column("vendor_name", sa.String(length=180), nullable=True),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("payment_method", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("rejection_reason", sa.String(length=255), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_by", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.CheckConstraint("amount > 0", name=op.f("ck_exp_expenses_positive_amount")),
        sa.CheckConstraint("tax_amount >= 0", name=op.f("ck_exp_expenses_non_negative_tax")),
        sa.CheckConstraint("total_amount > 0", name=op.f("ck_exp_expenses_positive_total")),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["exp_categories.id"],
            name=op.f("fk_exp_expenses_category_id_exp_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_exp_expenses_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exp_expenses")),
        sa.UniqueConstraint("tenant_id", "expense_number", name="uq_exp_expenses_tenant_number"),
    )
    op.create_index(
        op.f("ix_exp_expenses_category_id"), "exp_expenses", ["category_id"], unique=False
    )
    op.create_index(
        op.f("ix_exp_expenses_expense_date"), "exp_expenses", ["expense_date"], unique=False
    )
    op.create_index(op.f("ix_exp_expenses_status"), "exp_expenses", ["status"], unique=False)
    op.create_index(op.f("ix_exp_expenses_tenant_id"), "exp_expenses", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_exp_expenses_vendor_id"), "exp_expenses", ["vendor_id"], unique=False)


def downgrade() -> None:
    """Drop exp_expenses and exp_categories tables."""
    op.drop_index(op.f("ix_exp_expenses_vendor_id"), table_name="exp_expenses")
    op.drop_index(op.f("ix_exp_expenses_tenant_id"), table_name="exp_expenses")
    op.drop_index(op.f("ix_exp_expenses_status"), table_name="exp_expenses")
    op.drop_index(op.f("ix_exp_expenses_expense_date"), table_name="exp_expenses")
    op.drop_index(op.f("ix_exp_expenses_category_id"), table_name="exp_expenses")
    op.drop_table("exp_expenses")
    op.drop_index(op.f("ix_exp_categories_tenant_id"), table_name="exp_categories")
    op.drop_table("exp_categories")
