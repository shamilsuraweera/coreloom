"""Create inv_stock_balances and inv_stock_movements tables.

Revision ID: 0006_inventory_module
Revises: 0005_crm_module
Create Date: 2027-01-01 19:25:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006_inventory_module"
down_revision: str | Sequence[str] | None = "0005_crm_module"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create inv_stock_balances and inv_stock_movements tables."""
    op.create_table(
        "inv_stock_balances",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=180), nullable=False),
        sa.Column("unit_of_measure", sa.String(length=32), nullable=False),
        sa.Column("on_hand", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("reorder_level", sa.Numeric(precision=14, scale=2), nullable=False),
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
        sa.CheckConstraint(
            "reorder_level >= 0", name=op.f("ck_inv_stock_balances_non_negative_reorder_level")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_inv_stock_balances_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inv_stock_balances")),
        sa.UniqueConstraint("tenant_id", "item_id", name="uq_inv_stock_tenant_item"),
        sa.UniqueConstraint("tenant_id", "sku", name="uq_inv_stock_tenant_sku"),
    )
    op.create_index(
        op.f("ix_inv_stock_balances_item_id"), "inv_stock_balances", ["item_id"], unique=False
    )
    op.create_index(
        op.f("ix_inv_stock_balances_tenant_id"), "inv_stock_balances", ["tenant_id"], unique=False
    )

    op.create_table(
        "inv_stock_movements",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("stock_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("movement_type", sa.String(length=24), nullable=False),
        sa.Column("quantity_delta", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column("notes", sa.String(length=255), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "quantity_delta != 0", name=op.f("ck_inv_stock_movements_non_zero_delta")
        ),
        sa.ForeignKeyConstraint(
            ["stock_item_id"],
            ["inv_stock_balances.id"],
            name=op.f("fk_inv_stock_movements_stock_item_id_inv_stock_balances"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_inv_stock_movements_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inv_stock_movements")),
    )
    op.create_index(
        op.f("ix_inv_stock_movements_movement_type"),
        "inv_stock_movements",
        ["movement_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_inv_stock_movements_reference"),
        "inv_stock_movements",
        ["reference"],
        unique=False,
    )
    op.create_index(
        op.f("ix_inv_stock_movements_stock_item_id"),
        "inv_stock_movements",
        ["stock_item_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_inv_stock_movements_tenant_id"),
        "inv_stock_movements",
        ["tenant_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop inv_stock_movements and inv_stock_balances tables."""
    op.drop_index(op.f("ix_inv_stock_movements_tenant_id"), table_name="inv_stock_movements")
    op.drop_index(op.f("ix_inv_stock_movements_stock_item_id"), table_name="inv_stock_movements")
    op.drop_index(op.f("ix_inv_stock_movements_reference"), table_name="inv_stock_movements")
    op.drop_index(op.f("ix_inv_stock_movements_movement_type"), table_name="inv_stock_movements")
    op.drop_table("inv_stock_movements")
    op.drop_index(op.f("ix_inv_stock_balances_tenant_id"), table_name="inv_stock_balances")
    op.drop_index(op.f("ix_inv_stock_balances_item_id"), table_name="inv_stock_balances")
    op.drop_table("inv_stock_balances")
