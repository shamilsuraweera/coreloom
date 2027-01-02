"""Add paid_at columns to sales_orders and po_orders.

Revision ID: 0010_sales_purchasing_payments
Revises: 0009_credit_bills_module
Create Date: 2027-01-02 18:28:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010_sales_purchasing_payments"
down_revision: str | Sequence[str] | None = "0009_credit_bills_module"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add nullable paid_at timestamp columns to sales_orders and po_orders."""
    op.add_column("sales_orders", sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("po_orders", sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Drop paid_at columns from po_orders and sales_orders."""
    op.drop_column("po_orders", "paid_at")
    op.drop_column("sales_orders", "paid_at")
