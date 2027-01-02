"""Create vb_vendor_bills and vb_bill_payments tables.

Revision ID: 0011_vendor_bills_module
Revises: 0010_sales_purchasing_payments
Create Date: 2027-01-02 18:35:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0011_vendor_bills_module"
down_revision: str | Sequence[str] | None = "0010_sales_purchasing_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create vb_vendor_bills and vb_bill_payments tables."""
    op.create_table(
        "vb_vendor_bills",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_number", sa.String(length=64), nullable=False),
        sa.Column("vendor_invoice_ref", sa.String(length=120), nullable=True),
        sa.Column("source_type", sa.String(length=24), nullable=False),
        sa.Column("reference_doc", sa.String(length=120), nullable=True),
        sa.Column("vendor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("vendor_code", sa.String(length=64), nullable=True),
        sa.Column("vendor_name", sa.String(length=180), nullable=False),
        sa.Column("bill_date", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("amount_paid", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("credited_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("balance_due", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("total_amount > 0", name=op.f("ck_vb_vendor_bills_positive_total")),
        sa.CheckConstraint("amount_paid >= 0", name=op.f("ck_vb_vendor_bills_non_negative_paid")),
        sa.CheckConstraint(
            "credited_amount >= 0", name=op.f("ck_vb_vendor_bills_non_negative_credited")
        ),
        sa.CheckConstraint(
            "balance_due >= 0", name=op.f("ck_vb_vendor_bills_non_negative_balance")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_vb_vendor_bills_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vb_vendor_bills")),
        sa.UniqueConstraint("tenant_id", "bill_number", name="uq_vb_bills_tenant_number"),
    )
    op.create_index(op.f("ix_vb_vendor_bills_bill_date"), "vb_vendor_bills", ["bill_date"])
    op.create_index(op.f("ix_vb_vendor_bills_due_date"), "vb_vendor_bills", ["due_date"])
    op.create_index(op.f("ix_vb_vendor_bills_reference_doc"), "vb_vendor_bills", ["reference_doc"])
    op.create_index(op.f("ix_vb_vendor_bills_status"), "vb_vendor_bills", ["status"])
    op.create_index(op.f("ix_vb_vendor_bills_tenant_id"), "vb_vendor_bills", ["tenant_id"])
    op.create_index(op.f("ix_vb_vendor_bills_vendor_id"), "vb_vendor_bills", ["vendor_id"])

    op.create_table(
        "vb_bill_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_number", sa.String(length=80), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("payment_method", sa.String(length=32), nullable=False),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint("amount > 0", name=op.f("ck_vb_bill_payments_positive_payment_amount")),
        sa.ForeignKeyConstraint(
            ["bill_id"],
            ["vb_vendor_bills.id"],
            name=op.f("fk_vb_bill_payments_bill_id_vb_vendor_bills"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_vb_bill_payments_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vb_bill_payments")),
        sa.UniqueConstraint("tenant_id", "payment_number", name="uq_vb_payments_tenant_number"),
    )
    op.create_index(op.f("ix_vb_bill_payments_bill_id"), "vb_bill_payments", ["bill_id"])
    op.create_index(op.f("ix_vb_bill_payments_tenant_id"), "vb_bill_payments", ["tenant_id"])


def downgrade() -> None:
    """Drop vb_bill_payments and vb_vendor_bills tables."""
    op.drop_index(op.f("ix_vb_bill_payments_tenant_id"), table_name="vb_bill_payments")
    op.drop_index(op.f("ix_vb_bill_payments_bill_id"), table_name="vb_bill_payments")
    op.drop_table("vb_bill_payments")
    op.drop_index(op.f("ix_vb_vendor_bills_vendor_id"), table_name="vb_vendor_bills")
    op.drop_index(op.f("ix_vb_vendor_bills_tenant_id"), table_name="vb_vendor_bills")
    op.drop_index(op.f("ix_vb_vendor_bills_status"), table_name="vb_vendor_bills")
    op.drop_index(op.f("ix_vb_vendor_bills_reference_doc"), table_name="vb_vendor_bills")
    op.drop_index(op.f("ix_vb_vendor_bills_due_date"), table_name="vb_vendor_bills")
    op.drop_index(op.f("ix_vb_vendor_bills_bill_date"), table_name="vb_vendor_bills")
    op.drop_table("vb_vendor_bills")
