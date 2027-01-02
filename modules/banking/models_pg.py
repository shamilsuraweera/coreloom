"""SQLAlchemy models owned exclusively by the banking module."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin


class BankAccount(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Company bank account mapped to a Cash/Bank GL account (default 1000)."""

    __tablename__ = "bnk_accounts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "account_code", name="uq_bnk_accounts_tenant_code"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    account_code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    institution: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    account_number_last4: Mapped[str] = mapped_column(String(4), default="", nullable=False)
    gl_account_code: Mapped[str] = mapped_column(String(32), default="1000", nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    opening_balance: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)

    statement_lines: Mapped[list[BankStatementLine]] = relationship(
        back_populates="bank_account",
        cascade="all, delete-orphan",
    )
    sessions: Mapped[list[BankReconciliationSession]] = relationship(
        back_populates="bank_account",
        cascade="all, delete-orphan",
    )


class BankStatementLine(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Imported external bank statement transaction line."""

    __tablename__ = "bnk_statement_lines"
    __table_args__ = (
        UniqueConstraint(
            "bank_account_id", "external_ref", name="uq_bnk_stmt_lines_account_extref"
        ),
        CheckConstraint("amount <> 0", name="non_zero_amount"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("bnk_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    external_ref: Mapped[str] = mapped_column(String(120), nullable=False)
    txn_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    balance_after: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="unmatched", nullable=False, index=True)
    matched_entry_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)

    bank_account: Mapped[BankAccount] = relationship(back_populates="statement_lines")


class BankLedgerMovement(UUID7PrimaryKeyMixin, Base):
    """Event-synced book-side cash movement ingested from `accounting.journal.posted`."""

    __tablename__ = "bnk_ledger_movements"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "source_event_id",
            "gl_account_code",
            name="uq_bnk_ledger_tenant_event_gl",
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entry_number: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    gl_account_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    reference: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    source_event_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="unmatched", nullable=False, index=True)
    matched_statement_line_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("bnk_statement_lines.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )


class BankReconciliationSession(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Formal reconciliation sign-off snapshot for a bank account as of a statement date."""

    __tablename__ = "bnk_reconciliation_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "session_number", name="uq_bnk_rec_sessions_tenant_number"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    bank_account_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("bnk_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    session_number: Mapped[str] = mapped_column(String(64), nullable=False)
    statement_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    statement_ending_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    book_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reconciled_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    difference: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="closed", nullable=False)
    notes: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)

    bank_account: Mapped[BankAccount] = relationship(back_populates="sessions")
