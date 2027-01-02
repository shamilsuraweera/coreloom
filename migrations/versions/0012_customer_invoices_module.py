"""Create ci_customer_invoices and ci_invoice_payments tables.

Revision ID: 0012_customer_invoices_module
Revises: 0011_vendor_bills_module
Create Date: 2027-01-02 18:50:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0012_customer_invoices_module"
down_revision: str | Sequence[str] | None = "0011_vendor_bills_module"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ci_customer_invoices and ci_invoice_payments tables."""
    op.create_table(
        "ci_customer_invoices",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invoice_number", sa.String(length=64), nullable=False),
        sa.Column("source_type", sa.String(length=24), nullable=False),
        sa.Column("reference_doc", sa.String(length=120), nullable=True),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("customer_code", sa.String(length=64), nullable=True),
        sa.Column("customer_name", sa.String(length=180), nullable=False),
        sa.Column("revenue_account_code", sa.String(length=32), nullable=False),
        sa.Column("invoice_date", sa.Date(), nullable=False),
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
        sa.CheckConstraint("total_amount > 0", name=op.f("ck_ci_customer_invoices_positive_total")),
        sa.CheckConstraint(
            "amount_paid >= 0", name=op.f("ck_ci_customer_invoices_non_negative_paid")
        ),
        sa.CheckConstraint(
            "credited_amount >= 0", name=op.f("ck_ci_customer_invoices_non_negative_credited")
        ),
        sa.CheckConstraint(
            "balance_due >= 0", name=op.f("ck_ci_customer_invoices_non_negative_balance")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_ci_customer_invoices_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ci_customer_invoices")),
        sa.UniqueConstraint("tenant_id", "invoice_number", name="uq_ci_invoices_tenant_number"),
    )
    op.create_index(
        op.f("ix_ci_customer_invoices_customer_id"), "ci_customer_invoices", ["customer_id"]
    )
    op.create_index(op.f("ix_ci_customer_invoices_due_date"), "ci_customer_invoices", ["due_date"])
    op.create_index(
        op.f("ix_ci_customer_invoices_invoice_date"), "ci_customer_invoices", ["invoice_date"]
    )
    op.create_index(
        op.f("ix_ci_customer_invoices_reference_doc"), "ci_customer_invoices", ["reference_doc"]
    )
    op.create_index(op.f("ix_ci_customer_invoices_status"), "ci_customer_invoices", ["status"])
    op.create_index(
        op.f("ix_ci_customer_invoices_tenant_id"), "ci_customer_invoices", ["tenant_id"]
    )

    op.create_table(
        "ci_invoice_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_number", sa.String(length=80), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("payment_method", sa.String(length=32), nullable=False),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "amount > 0", name=op.f("ck_ci_invoice_payments_positive_payment_amount")
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["ci_customer_invoices.id"],
            name=op.f("fk_ci_invoice_payments_invoice_id_ci_customer_invoices"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_ci_invoice_payments_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ci_invoice_payments")),
        sa.UniqueConstraint("tenant_id", "payment_number", name="uq_ci_payments_tenant_number"),
    )
    op.create_index(
        op.f("ix_ci_invoice_payments_invoice_id"), "ci_invoice_payments", ["invoice_id"]
    )
    op.create_index(op.f("ix_ci_invoice_payments_tenant_id"), "ci_invoice_payments", ["tenant_id"])


def downgrade() -> None:
    """Drop ci_invoice_payments and ci_customer_invoices tables."""
    op.drop_index(op.f("ix_ci_invoice_payments_tenant_id"), table_name="ci_invoice_payments")
    op.drop_index(op.f("ix_ci_invoice_payments_invoice_id"), table_name="ci_invoice_payments")
    op.drop_table("ci_invoice_payments")
    op.drop_index(op.f("ix_ci_customer_invoices_tenant_id"), table_name="ci_customer_invoices")
    op.drop_index(op.f("ix_ci_customer_invoices_status"), table_name="ci_customer_invoices")
    op.drop_index(op.f("ix_ci_customer_invoices_reference_doc"), table_name="ci_customer_invoices")
    op.drop_index(op.f("ix_ci_customer_invoices_invoice_date"), table_name="ci_customer_invoices")
    op.drop_index(op.f("ix_ci_customer_invoices_due_date"), table_name="ci_customer_invoices")
    op.drop_index(op.f("ix_ci_customer_invoices_customer_id"), table_name="ci_customer_invoices")
    op.drop_table("ci_customer_invoices")
