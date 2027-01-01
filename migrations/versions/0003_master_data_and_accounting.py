"""Create master_data and accounting tables.

Revision ID: 0003_master_data_and_accounting
Revises: 0002_core_auth_rbac_tenant
Create Date: 2027-01-01 18:50:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003_master_data_and_accounting"
down_revision: str | Sequence[str] | None = "0002_core_auth_rbac_tenant"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create md_items, md_partners, acc_accounts, acc_journal_entries, acc_journal_lines."""
    op.create_table(
        "md_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=180), nullable=False),
        sa.Column("item_type", sa.String(length=24), nullable=False),
        sa.Column("unit_of_measure", sa.String(length=32), nullable=False),
        sa.Column("base_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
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
        sa.CheckConstraint("base_price >= 0", name=op.f("ck_md_items_non_negative_price")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_md_items_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_md_items")),
        sa.UniqueConstraint("tenant_id", "sku", name="uq_md_items_tenant_sku"),
    )
    op.create_index(op.f("ix_md_items_tenant_id"), "md_items", ["tenant_id"], unique=False)

    op.create_table(
        "md_partners",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=180), nullable=False),
        sa.Column("partner_type", sa.String(length=24), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("tax_id", sa.String(length=64), nullable=True),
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
            name=op.f("fk_md_partners_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_md_partners")),
        sa.UniqueConstraint("tenant_id", "code", name="uq_md_partners_tenant_code"),
    )
    op.create_index(op.f("ix_md_partners_tenant_id"), "md_partners", ["tenant_id"], unique=False)

    op.create_table(
        "acc_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("account_type", sa.String(length=24), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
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
            name=op.f("fk_acc_accounts_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_acc_accounts")),
        sa.UniqueConstraint("tenant_id", "code", name="uq_acc_accounts_tenant_code"),
    )
    op.create_index(op.f("ix_acc_accounts_tenant_id"), "acc_accounts", ["tenant_id"], unique=False)

    op.create_table(
        "acc_journal_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entry_number", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_acc_journal_entries_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_acc_journal_entries")),
        sa.UniqueConstraint("tenant_id", "entry_number", name="uq_acc_journals_tenant_number"),
    )
    op.create_index(
        op.f("ix_acc_journal_entries_tenant_id"),
        "acc_journal_entries",
        ["tenant_id"],
        unique=False,
    )

    op.create_table(
        "acc_journal_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entry_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("debit", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("credit", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("memo", sa.String(length=255), nullable=False),
        sa.CheckConstraint("debit >= 0", name=op.f("ck_acc_journal_lines_non_negative_debit")),
        sa.CheckConstraint("credit >= 0", name=op.f("ck_acc_journal_lines_non_negative_credit")),
        sa.CheckConstraint(
            "(debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0)",
            name=op.f("ck_acc_journal_lines_single_side_amount"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["acc_accounts.id"],
            name=op.f("fk_acc_journal_lines_account_id_acc_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["acc_journal_entries.id"],
            name=op.f("fk_acc_journal_lines_entry_id_acc_journal_entries"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_acc_journal_lines")),
    )
    op.create_index(
        op.f("ix_acc_journal_lines_account_id"),
        "acc_journal_lines",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_acc_journal_lines_entry_id"),
        "acc_journal_lines",
        ["entry_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop accounting and master_data tables."""
    op.drop_index(op.f("ix_acc_journal_lines_entry_id"), table_name="acc_journal_lines")
    op.drop_index(op.f("ix_acc_journal_lines_account_id"), table_name="acc_journal_lines")
    op.drop_table("acc_journal_lines")
    op.drop_index(op.f("ix_acc_journal_entries_tenant_id"), table_name="acc_journal_entries")
    op.drop_table("acc_journal_entries")
    op.drop_index(op.f("ix_acc_accounts_tenant_id"), table_name="acc_accounts")
    op.drop_table("acc_accounts")
    op.drop_index(op.f("ix_md_partners_tenant_id"), table_name="md_partners")
    op.drop_table("md_partners")
    op.drop_index(op.f("ix_md_items_tenant_id"), table_name="md_items")
    op.drop_table("md_items")
