"""Create core_outbox_events table.

Revision ID: 0001_initial_outbox
Revises:
Create Date: 2027-01-01 14:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_outbox"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the PostgreSQL transactional outbox table."""
    op.create_table(
        "core_outbox_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=120), nullable=False),
        sa.Column("aggregate_type", sa.String(length=80), nullable=False),
        sa.Column("aggregate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_core_outbox_events")),
    )
    op.create_index(
        op.f("ix_core_outbox_events_event_type"),
        "core_outbox_events",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        "ix_core_outbox_events_unpublished",
        "core_outbox_events",
        ["published_at", "occurred_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the PostgreSQL transactional outbox table."""
    op.drop_index("ix_core_outbox_events_unpublished", table_name="core_outbox_events")
    op.drop_index(op.f("ix_core_outbox_events_event_type"), table_name="core_outbox_events")
    op.drop_table("core_outbox_events")
