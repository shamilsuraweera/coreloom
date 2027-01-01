"""Company/tenant model, configuration, and default tenant helper."""

from __future__ import annotations

from sqlalchemy import Boolean, String, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin


class Tenant(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Logical company / tenant owning users, roles, and domain data."""

    __tablename__ = "core_tenants"

    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    settings: Mapped[dict[str, object]] = mapped_column(JSONB, default=dict, nullable=False)


async def get_or_create_default_tenant(
    session: AsyncSession,
    *,
    slug: str = "default",
    name: str = "Default Company",
) -> Tenant:
    """Return the default tenant, creating it if it does not yet exist."""
    result = await session.execute(select(Tenant).where(Tenant.slug == slug))
    tenant = result.scalar_one_or_none()
    if tenant is None:
        tenant = Tenant(slug=slug, name=name, is_active=True, settings={})
        session.add(tenant)
        await session.flush()
    return tenant
