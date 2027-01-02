"""Create bnk_accounts, bnk_statement_lines, bnk_ledger_movements, and bnk_reconciliation_sessions.

Revision ID: 0013_banking_module
Revises: 0012_customer_invoices_module
Create Date: 2027-01-02 19:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_banking_module"
down_revision: str | Sequence[str] | None = "0012_customer_invoices_module"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create banking & reconciliation tables."""
    op.create_table(
        "bnk_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("account_code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("institution", sa.String(length=120), nullable=False),
        sa.Column("account_number_last4", sa.String(length=4), nullable=False),
        sa.Column("gl_account_code", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("opening_balance", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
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
            name=op.f("fk_bnk_accounts_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bnk_accounts")),
        sa.UniqueConstraint("tenant_id", "account_code", name="uq_bnk_accounts_tenant_code"),
    )
    op.create_index(op.f("ix_bnk_accounts_tenant_id"), "bnk_accounts", ["tenant_id"])

    op.create_table(
        "bnk_statement_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bank_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("external_ref", sa.String(length=120), nullable=False),
        sa.Column("txn_date", sa.Date(), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("balance_after", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("matched_entry_number", sa.String(length=80), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("amount <> 0", name=op.f("ck_bnk_statement_lines_non_zero_amount")),
        sa.ForeignKeyConstraint(
            ["bank_account_id"],
            ["bnk_accounts.id"],
            name=op.f("fk_bnk_statement_lines_bank_account_id_bnk_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_bnk_statement_lines_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bnk_statement_lines")),
        sa.UniqueConstraint(
            "bank_account_id", "external_ref", name="uq_bnk_stmt_lines_account_extref"
        ),
    )
    op.create_index(
        op.f("ix_bnk_statement_lines_bank_account_id"), "bnk_statement_lines", ["bank_account_id"]
    )
    op.create_index(op.f("ix_bnk_statement_lines_status"), "bnk_statement_lines", ["status"])
    op.create_index(op.f("ix_bnk_statement_lines_tenant_id"), "bnk_statement_lines", ["tenant_id"])
    op.create_index(op.f("ix_bnk_statement_lines_txn_date"), "bnk_statement_lines", ["txn_date"])

    op.create_table(
        "bnk_ledger_movements",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entry_number", sa.String(length=80), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("gl_account_code", sa.String(length=32), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("source_event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("matched_statement_line_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["matched_statement_line_id"],
            ["bnk_statement_lines.id"],
            name=op.f("fk_bnk_ledger_movements_matched_statement_line_id_bnk_statement_lines"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_bnk_ledger_movements_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bnk_ledger_movements")),
        sa.UniqueConstraint(
            "tenant_id",
            "source_event_id",
            "gl_account_code",
            name="uq_bnk_ledger_tenant_event_gl",
        ),
    )
    op.create_index(
        op.f("ix_bnk_ledger_movements_entry_date"), "bnk_ledger_movements", ["entry_date"]
    )
    op.create_index(
        op.f("ix_bnk_ledger_movements_entry_number"), "bnk_ledger_movements", ["entry_number"]
    )
    op.create_index(
        op.f("ix_bnk_ledger_movements_gl_account_code"),
        "bnk_ledger_movements",
        ["gl_account_code"],
    )
    op.create_index(
        op.f("ix_bnk_ledger_movements_matched_statement_line_id"),
        "bnk_ledger_movements",
        ["matched_statement_line_id"],
    )
    op.create_index(op.f("ix_bnk_ledger_movements_status"), "bnk_ledger_movements", ["status"])
    op.create_index(
        op.f("ix_bnk_ledger_movements_tenant_id"), "bnk_ledger_movements", ["tenant_id"]
    )

    op.create_table(
        "bnk_reconciliation_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bank_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_number", sa.String(length=64), nullable=False),
        sa.Column("statement_date", sa.Date(), nullable=False),
        sa.Column("statement_ending_balance", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("book_balance", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("reconciled_balance", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("difference", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("notes", sa.String(length=500), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by", postgresql.UUID(as_uuid=True), nullable=True),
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
            ["bank_account_id"],
            ["bnk_accounts.id"],
            name=op.f("fk_bnk_reconciliation_sessions_bank_account_id_bnk_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["core_tenants.id"],
            name=op.f("fk_bnk_reconciliation_sessions_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bnk_reconciliation_sessions")),
        sa.UniqueConstraint(
            "tenant_id", "session_number", name="uq_bnk_rec_sessions_tenant_number"
        ),
    )
    op.create_index(
        op.f("ix_bnk_reconciliation_sessions_bank_account_id"),
        "bnk_reconciliation_sessions",
        ["bank_account_id"],
    )
    op.create_index(
        op.f("ix_bnk_reconciliation_sessions_statement_date"),
        "bnk_reconciliation_sessions",
        ["statement_date"],
    )
    op.create_index(
        op.f("ix_bnk_reconciliation_sessions_tenant_id"),
        "bnk_reconciliation_sessions",
        ["tenant_id"],
    )


def downgrade() -> None:
    """Drop banking & reconciliation tables."""
    op.drop_index(
        op.f("ix_bnk_reconciliation_sessions_tenant_id"), table_name="bnk_reconciliation_sessions"
    )
    op.drop_index(
        op.f("ix_bnk_reconciliation_sessions_statement_date"),
        table_name="bnk_reconciliation_sessions",
    )
    op.drop_index(
        op.f("ix_bnk_reconciliation_sessions_bank_account_id"),
        table_name="bnk_reconciliation_sessions",
    )
    op.drop_table("bnk_reconciliation_sessions")

    op.drop_index(op.f("ix_bnk_ledger_movements_tenant_id"), table_name="bnk_ledger_movements")
    op.drop_index(op.f("ix_bnk_ledger_movements_status"), table_name="bnk_ledger_movements")
    op.drop_index(
        op.f("ix_bnk_ledger_movements_matched_statement_line_id"),
        table_name="bnk_ledger_movements",
    )
    op.drop_index(
        op.f("ix_bnk_ledger_movements_gl_account_code"), table_name="bnk_ledger_movements"
    )
    op.drop_index(op.f("ix_bnk_ledger_movements_entry_number"), table_name="bnk_ledger_movements")
    op.drop_index(op.f("ix_bnk_ledger_movements_entry_date"), table_name="bnk_ledger_movements")
    op.drop_table("bnk_ledger_movements")

    op.drop_index(op.f("ix_bnk_statement_lines_txn_date"), table_name="bnk_statement_lines")
    op.drop_index(op.f("ix_bnk_statement_lines_tenant_id"), table_name="bnk_statement_lines")
    op.drop_index(op.f("ix_bnk_statement_lines_status"), table_name="bnk_statement_lines")
    op.drop_index(op.f("ix_bnk_statement_lines_bank_account_id"), table_name="bnk_statement_lines")
    op.drop_table("bnk_statement_lines")

    op.drop_index(op.f("ix_bnk_accounts_tenant_id"), table_name="bnk_accounts")
    op.drop_table("bnk_accounts")
