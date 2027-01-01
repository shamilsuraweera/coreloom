"""Idempotent bootstrap seed script for tenant, RBAC roles, permissions, and admin user.

Usage:
    uv run python -m core.seed
    uv run python -m core.seed --email admin@example.com --password 'strong-password'
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from core.auth import AuthService
from core.config import get_settings
from core.database import PostgresManager
from core.kernel import ModuleRegistry
from core.rbac import Role, sync_permissions
from core.tenant import get_or_create_default_tenant


async def seed_core(
    *,
    admin_email: str | None = None,
    admin_password: str | None = None,
    admin_name: str | None = None,
) -> None:
    """Seed default tenant, module permissions, system roles, and optional admin user."""
    settings = get_settings()
    registry = ModuleRegistry()
    registry.discover_and_load(settings.enabled_modules)

    pg = PostgresManager(settings)
    pg.init()
    try:
        async with pg.session() as session, session.begin():
            tenant = await get_or_create_default_tenant(
                session,
                slug=settings.default_tenant_slug,
                name=settings.default_tenant_name,
            )
            all_perms = await sync_permissions(session, registry.all_permissions())

            admin_role_res = await session.execute(
                select(Role).where(Role.tenant_id == tenant.id, Role.name == "Admin")
            )
            admin_role = admin_role_res.scalar_one_or_none()
            if admin_role is None:
                admin_role = Role(
                    tenant_id=tenant.id,
                    name="Admin",
                    description="Full platform and module access",
                    is_system=True,
                )
                session.add(admin_role)
            admin_role.permissions = list(all_perms)

            viewer_role_res = await session.execute(
                select(Role).where(Role.tenant_id == tenant.id, Role.name == "Viewer")
            )
            viewer_role = viewer_role_res.scalar_one_or_none()
            if viewer_role is None:
                viewer_role = Role(
                    tenant_id=tenant.id,
                    name="Viewer",
                    description="Read-only access across enabled modules",
                    is_system=True,
                )
                session.add(viewer_role)
            viewer_role.permissions = [p for p in all_perms if p.action == "read"]

            await session.flush()

            email = admin_email or settings.bootstrap_admin_email
            password = admin_password or settings.bootstrap_admin_password
            full_name = admin_name or settings.bootstrap_admin_name

            if email and password:
                auth = AuthService(session)
                existing_user = await auth.get_user_by_email(email)
                if existing_user is None:
                    await auth.create_user(
                        tenant_id=tenant.id,
                        email=email,
                        full_name=full_name,
                        password=password,
                        is_superuser=True,
                        roles=[admin_role],
                    )
                    print(f"Created bootstrap admin user: {email}")
                else:
                    print(f"Admin user already exists: {email}")
            else:
                print(
                    "Skipped admin user creation. Set BOOTSTRAP_ADMIN_EMAIL & "
                    "BOOTSTRAP_ADMIN_PASSWORD in .env or pass --email and --password."
                )

            print(
                f"Seeded tenant '{tenant.slug}', {len(all_perms)} permissions, "
                "and roles [Admin, Viewer]."
            )
    finally:
        await pg.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Coreloom tenant, RBAC, and admin account.")
    parser.add_argument("--email", help="Bootstrap admin email")
    parser.add_argument("--password", help="Bootstrap admin password")
    parser.add_argument("--name", help="Bootstrap admin full name")
    args = parser.parse_args()
    asyncio.run(
        seed_core(
            admin_email=args.email,
            admin_password=args.password,
            admin_name=args.name,
        )
    )


if __name__ == "__main__":
    main()
