"""Create core tenant, RBAC, and authentication tables.

Revision ID: 0002_core_auth_rbac_tenant
Revises: 0001_initial_outbox
Create Date: 2027-01-01 14:50:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002_core_auth_rbac_tenant"
down_revision: str | Sequence[str] | None = "0001_initial_outbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create core_tenants, core_permissions, core_roles, core_users, and join tables."""
    op.create_table(
        "core_tenants",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_core_tenants")),
    )
    op.create_index(op.f("ix_core_tenants_slug"), "core_tenants", ["slug"], unique=True)

    op.create_table(
        "core_permissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("module", sa.String(length=64), nullable=False),
        sa.Column("resource", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_core_permissions")),
        sa.UniqueConstraint("module", "resource", "action", name="uq_core_permissions_triple"),
    )
    op.create_index(op.f("ix_core_permissions_code"), "core_permissions", ["code"], unique=True)
    op.create_index(
        op.f("ix_core_permissions_module"), "core_permissions", ["module"], unique=False
    )

    op.create_table(
        "core_roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("is_system", sa.Boolean(), nullable=False),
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
            name=op.f("fk_core_roles_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_core_roles")),
        sa.UniqueConstraint("tenant_id", "name", name="uq_core_roles_tenant_name"),
    )
    op.create_index(op.f("ix_core_roles_tenant_id"), "core_roles", ["tenant_id"], unique=False)

    op.create_table(
        "core_users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=160), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_superuser", sa.Boolean(), nullable=False),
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
            name=op.f("fk_core_users_tenant_id_core_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_core_users")),
    )
    op.create_index(op.f("ix_core_users_email"), "core_users", ["email"], unique=True)
    op.create_index(op.f("ix_core_users_tenant_id"), "core_users", ["tenant_id"], unique=False)

    op.create_table(
        "core_role_permissions",
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["permission_id"],
            ["core_permissions.id"],
            name=op.f("fk_core_role_permissions_permission_id_core_permissions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["core_roles.id"],
            name=op.f("fk_core_role_permissions_role_id_core_roles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("role_id", "permission_id", name=op.f("pk_core_role_permissions")),
    )

    op.create_table(
        "core_user_roles",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["core_roles.id"],
            name=op.f("fk_core_user_roles_role_id_core_roles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["core_users.id"],
            name=op.f("fk_core_user_roles_user_id_core_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "role_id", name=op.f("pk_core_user_roles")),
    )


def downgrade() -> None:
    """Drop core auth, RBAC, and tenant tables."""
    op.drop_table("core_user_roles")
    op.drop_table("core_role_permissions")
    op.drop_index(op.f("ix_core_users_tenant_id"), table_name="core_users")
    op.drop_index(op.f("ix_core_users_email"), table_name="core_users")
    op.drop_table("core_users")
    op.drop_index(op.f("ix_core_roles_tenant_id"), table_name="core_roles")
    op.drop_table("core_roles")
    op.drop_index(op.f("ix_core_permissions_module"), table_name="core_permissions")
    op.drop_index(op.f("ix_core_permissions_code"), table_name="core_permissions")
    op.drop_table("core_permissions")
    op.drop_index(op.f("ix_core_tenants_slug"), table_name="core_tenants")
    op.drop_table("core_tenants")
