"""Role-Based Access Control (Module -> Resource -> Action)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import Boolean, Column, ForeignKey, String, Table, UniqueConstraint, select
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin

role_permissions = Table(
    "core_role_permissions",
    Base.metadata,
    Column(
        "role_id",
        PG_UUID(as_uuid=True),
        ForeignKey("core_roles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "permission_id",
        PG_UUID(as_uuid=True),
        ForeignKey("core_permissions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

user_roles = Table(
    "core_user_roles",
    Base.metadata,
    Column(
        "user_id",
        PG_UUID(as_uuid=True),
        ForeignKey("core_users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "role_id",
        PG_UUID(as_uuid=True),
        ForeignKey("core_roles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class Permission(UUID7PrimaryKeyMixin, Base):
    """Granular permission following `module:resource:action` format."""

    __tablename__ = "core_permissions"
    __table_args__ = (
        UniqueConstraint("module", "resource", "action", name="uq_core_permissions_triple"),
    )

    module: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)


class Role(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-scoped role grouping RBAC permissions."""

    __tablename__ = "core_roles"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_core_roles_tenant_name"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    permissions: Mapped[list[Permission]] = relationship(
        secondary=role_permissions,
        lazy="selectin",
    )


CORE_PERMISSIONS: tuple[str, ...] = (
    "core:module:read",
    "core:audit:read",
    "core:audit:export",
    "core:event:read",
    "core:user:read",
    "core:user:write",
    "core:role:read",
    "core:role:write",
)


def parse_permission_code(code: str) -> tuple[str, str, str]:
    """Validate and split a `module:resource:action` permission string."""
    parts = code.strip().split(":")
    if len(parts) != 3 or not all(parts):
        raise ValueError(
            f"Invalid permission code '{code}'. Expected format 'module:resource:action'."
        )
    return parts[0], parts[1], parts[2]


def has_permission(
    granted: Iterable[str],
    required: str,
    *,
    is_superuser: bool = False,
) -> bool:
    """Check exact or wildcard (`*`, `module:*`, `module:resource:*`) permission match."""
    if is_superuser:
        return True
    granted_set = set(granted)
    if "*" in granted_set or required in granted_set:
        return True
    module, resource, _action = parse_permission_code(required)
    return f"{module}:*" in granted_set or f"{module}:{resource}:*" in granted_set


def can_access_module(
    granted: Iterable[str],
    module_name: str,
    module_permissions: Sequence[str] = (),
    *,
    is_superuser: bool = False,
) -> bool:
    """Return True if a user holds at least one permission inside `module_name`."""
    if is_superuser:
        return True
    granted_set = set(granted)
    if "*" in granted_set or f"{module_name}:*" in granted_set:
        return True
    if any(p.startswith(f"{module_name}:") for p in granted_set):
        return True
    return any(has_permission(granted_set, code) for code in module_permissions)


async def sync_permissions(
    session: AsyncSession,
    permission_codes: Iterable[str],
) -> list[Permission]:
    """Ensure all supplied `module:resource:action` codes exist in `core_permissions`."""
    unique_codes = sorted(set(permission_codes))
    if not unique_codes:
        return []

    existing_result = await session.execute(
        select(Permission).where(Permission.code.in_(unique_codes))
    )
    existing_by_code = {perm.code: perm for perm in existing_result.scalars().all()}

    synced: list[Permission] = []
    for code in unique_codes:
        perm = existing_by_code.get(code)
        if perm is None:
            module, resource, action = parse_permission_code(code)
            perm = Permission(
                module=module,
                resource=resource,
                action=action,
                code=code,
                description=f"{action.title()} {resource} in {module}",
            )
            session.add(perm)
        synced.append(perm)

    await session.flush()
    return synced
