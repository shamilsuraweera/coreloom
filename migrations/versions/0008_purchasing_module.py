"""Create po_orders and po_order_lines tables.

Revision ID: 0008_purchasing_module
Revises: 0007_expenses_module
Create Date: 2027-01-02 18:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0008_purchasing_module"
down_revision: str | Sequence[str] | None = "0007_expenses_module"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create po_orders and po_order_lines tables."""
    op.create_table(
        "po_orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("po_number", sa.String(length=64), nullable=False),
        sa.Column("vendor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("vendor_code", sa.String(length=64), nullable=False),
        sa.Column("vendor_name", sa.String(length=180), nullable=False),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("billed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("total_amount >= 0", name=op.f("ck_po_orders_non_negative_total")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_po_orders_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_po_orders")),
        sa.UniqueConstraint("tenant_id", "po_number", name="uq_po_orders_tenant_number"),
    )
    op.create_index(op.f("ix_po_orders_status"), "po_orders", ["status"], unique=False)
    op.create_index(op.f("ix_po_orders_tenant_id"), "po_orders", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_po_orders_vendor_id"), "po_orders", ["vendor_id"], unique=False)

    op.create_table(
        "po_order_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("item_name", sa.String(length=180), nullable=False),
        sa.Column("item_type", sa.String(length=24), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("unit_cost", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("line_total", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_po_order_lines_positive_quantity")),
        sa.CheckConstraint("unit_cost >= 0", name=op.f("ck_po_order_lines_non_negative_cost")),
        sa.CheckConstraint(
            "line_total >= 0", name=op.f("ck_po_order_lines_non_negative_line_total")
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["po_orders.id"],
            name=op.f("fk_po_order_lines_order_id_po_orders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_po_order_lines")),
    )
    op.create_index(op.f("ix_po_order_lines_item_id"), "po_order_lines", ["item_id"], unique=False)
    op.create_index(
        op.f("ix_po_order_lines_order_id"), "po_order_lines", ["order_id"], unique=False
    )


def downgrade() -> None:
    """Drop po_order_lines and po_orders tables."""
    op.drop_index(op.f("ix_po_order_lines_order_id"), table_name="po_order_lines")
    op.drop_index(op.f("ix_po_order_lines_item_id"), table_name="po_order_lines")
    op.drop_table("po_order_lines")
    op.drop_index(op.f("ix_po_orders_vendor_id"), table_name="po_orders")
    op.drop_index(op.f("ix_po_orders_tenant_id"), table_name="po_orders")
    op.drop_index(op.f("ix_po_orders_status"), table_name="po_orders")
    op.drop_table("po_orders")
