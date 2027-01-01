"""Shared NiceGUI layout shell, RBAC-filtered sidebar, and core admin pages."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nicegui import app, ui
from sqlalchemy import func, select

from core.audit import AuditService
from core.auth import (
    AuthenticatedUser,
    AuthService,
    create_session_token,
    to_authenticated_user,
    verify_session_token,
)
from core.config import get_settings
from core.database import get_postgres_manager
from core.events import OutboxEvent
from core.rbac import can_access_module, has_permission
from core.tenant import Tenant
from core.ui.components import (
    data_table,
    empty_state,
    kpi_card,
    notify_error,
    notify_success,
    page_header,
    status_badge,
)

if TYPE_CHECKING:
    from core.events import EventBus, OutboxRelayWorker
    from core.kernel import ModuleManifest, ModuleRegistry

SESSION_STORAGE_KEY = "coreloom_session_token"


@dataclass(frozen=True, slots=True)
class CoreContext:
    """Shared runtime services injected into core NiceGUI pages."""

    registry: ModuleRegistry
    event_bus: EventBus
    outbox_worker: OutboxRelayWorker


async def get_current_ui_user() -> AuthenticatedUser | None:
    """Resolve the signed-in user from NiceGUI per-user storage."""
    token = app.storage.user.get(SESSION_STORAGE_KEY)
    if not token or not isinstance(token, str):
        return None
    verified = verify_session_token(token)
    if verified is None:
        app.storage.user.pop(SESSION_STORAGE_KEY, None)
        return None
    user_id, _tenant_id = verified
    pg = get_postgres_manager()
    async with pg.session() as session:
        user = await AuthService(session).get_user_by_id(user_id)
        if user is None or not user.is_active:
            app.storage.user.pop(SESSION_STORAGE_KEY, None)
            return None
        return to_authenticated_user(user)


async def get_tenant_name(tenant_id: uuid.UUID | None) -> str:
    if tenant_id is None:
        return get_settings().default_tenant_name
    pg = get_postgres_manager()
    async with pg.session() as session:
        result = await session.execute(select(Tenant.name).where(Tenant.id == tenant_id))
        name = result.scalar_one_or_none()
        return name or get_settings().default_tenant_name


def _visible_modules(
    registry: ModuleRegistry,
    user: AuthenticatedUser,
) -> list[ModuleManifest]:
    return [
        m
        for m in registry.modules
        if can_access_module(
            user.permissions,
            m.name,
            m.permissions,
            is_superuser=user.is_superuser,
        )
    ]


@contextmanager
def render_shell(
    *,
    ctx: CoreContext,
    user: AuthenticatedUser,
    tenant_name: str,
    title: str,
    active_route: str = "/",
) -> Generator[None]:
    """Render the shared Coreloom header, collapsible RBAC sidebar, and main content frame."""
    settings = get_settings()
    ui.colors(primary="#4f46e5", secondary="#0f172a", accent="#06b6d4")

    left_drawer = (
        ui.left_drawer(value=True, bordered=True)
        .classes("bg-slate-900 text-slate-100 p-3")
        .props("width=250")
    )

    with (
        ui.header(elevated=True).classes("bg-white text-slate-900 border-b border-slate-200 px-4"),
        ui.row().classes("items-center justify-between w-full"),
    ):
        with ui.row().classes("items-center gap-3"):
            ui.button(icon="menu", on_click=left_drawer.toggle).props("flat round dense")
            ui.icon("hub", size="sm").classes("text-indigo-600")
            ui.label(settings.app_name).classes("text-lg font-bold tracking-tight")
            status_badge(tenant_name, color="indigo-1").classes("text-indigo-800")

        with ui.row().classes("items-center gap-3"):
            with ui.column().classes("gap-0 items-end leading-tight"):
                ui.label(user.full_name).classes("text-sm font-medium")
                ui.label(user.email).classes("text-xs text-slate-500")

            def _logout() -> None:
                app.storage.user.pop(SESSION_STORAGE_KEY, None)
                ui.navigate.to("/login")

            ui.button("Sign out", icon="logout", on_click=_logout).props("flat dense")

    def _nav_item(label: str, icon: str, route: str) -> None:
        is_active = active_route == route
        classes = "w-full justify-start rounded-lg px-3 py-2 text-sm " + (
            "bg-indigo-600 text-white" if is_active else "text-slate-200 hover:bg-slate-800"
        )
        ui.button(
            label,
            icon=icon,
            on_click=lambda r=route: ui.navigate.to(r),
        ).props("flat no-caps align=left").classes(classes)

    with left_drawer:
        ui.label("WORKSPACE").classes("text-[11px] font-semibold text-slate-400 px-3 pt-2 pb-1")
        _nav_item("App Launcher", "apps", "/")

        visible_mods = _visible_modules(ctx.registry, user)
        if visible_mods:
            ui.label("MODULES").classes("text-[11px] font-semibold text-slate-400 px-3 pt-5 pb-1")
            for manifest in visible_mods:
                _nav_item(manifest.label, manifest.icon, manifest.route_prefix)

        show_admin = (
            user.is_superuser
            or has_permission(user.permissions, "core:module:read")
            or has_permission(user.permissions, "core:audit:read")
            or has_permission(user.permissions, "core:event:read")
        )
        if show_admin:
            ui.label("PLATFORM").classes("text-[11px] font-semibold text-slate-400 px-3 pt-5 pb-1")
            if has_permission(user.permissions, "core:module:read", is_superuser=user.is_superuser):
                _nav_item("Module Registry", "extension", "/admin/modules")
            if has_permission(user.permissions, "core:event:read", is_superuser=user.is_superuser):
                _nav_item("Outbox & Events", "bolt", "/admin/events")
            if has_permission(user.permissions, "core:audit:read", is_superuser=user.is_superuser):
                _nav_item("Audit Log", "history", "/admin/audit")

    with ui.column().classes("w-full max-w-7xl mx-auto p-6 gap-4"):
        page_header(title)
        yield


def register_core_pages(ctx: CoreContext) -> None:
    """Register built-in NiceGUI pages for auth, launcher, and platform administration."""

    @ui.page("/login")
    async def login_page() -> None:
        settings = get_settings()
        if await get_current_ui_user() is not None:
            ui.navigate.to("/")
            return

        ui.colors(primary="#4f46e5")
        with (
            ui.column().classes("w-full min-h-screen items-center justify-center bg-slate-100 p-4"),
            ui.card().classes("w-full max-w-md p-8 shadow-md border border-slate-200"),
        ):
            with ui.row().classes("items-center gap-2 mb-1"):
                ui.icon("hub", size="md").classes("text-indigo-600")
                ui.label(settings.app_name).classes("text-2xl font-bold text-slate-900")
            ui.label("Sign in to your modular business workspace").classes(
                "text-sm text-slate-500 mb-6"
            )

            email_input = ui.input("Email").props("outlined type=email").classes("w-full")
            password_input = (
                ui.input("Password", password=True, password_toggle_button=True)
                .props("outlined")
                .classes("w-full")
            )

            async def _submit() -> None:
                email = (email_input.value or "").strip()
                password = password_input.value or ""
                if not email or not password:
                    notify_error("Enter both email and password.")
                    return
                pg = get_postgres_manager()
                async with pg.session() as session:
                    user = await AuthService(session).authenticate(email, password)
                    if user is None:
                        notify_error("Invalid email or password.")
                        return
                    token = create_session_token(user.id, user.tenant_id)
                    app.storage.user[SESSION_STORAGE_KEY] = token
                    await AuditService().record(
                        module="core",
                        action="auth.login",
                        resource_type="user",
                        resource_id=user.id,
                        summary=f"User {user.email} signed in",
                        tenant_id=user.tenant_id,
                        actor_id=user.id,
                        actor_email=user.email,
                    )
                ui.navigate.to("/")

            password_input.on("keydown.enter", _submit)
            ui.button("Sign in", on_click=_submit, color="primary").classes(
                "w-full mt-4 py-2 font-medium"
            )
            ui.label(
                "First run? Execute `uv run python -m core.seed` to initialize tenant, "
                "roles, and admin user."
            ).classes("text-xs text-slate-400 mt-4 text-center")

    @ui.page("/")
    async def launcher_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        tenant_name = await get_tenant_name(user.tenant_id)
        pg = get_postgres_manager()
        async with pg.session() as session:
            pending_outbox = (
                await session.execute(
                    select(func.count(OutboxEvent.id)).where(OutboxEvent.published_at.is_(None))
                )
            ).scalar_one()

        visible_mods = _visible_modules(ctx.registry, user)
        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="App Launcher",
            active_route="/",
        ):
            with ui.row().classes("w-full gap-4 flex-wrap"):
                kpi_card("Enabled Modules", len(ctx.registry.modules), icon="extension")
                kpi_card("Visible To You", len(visible_mods), icon="verified_user")
                kpi_card(
                    "Pending Outbox",
                    pending_outbox,
                    icon="bolt",
                    hint=f"Worker processed: {ctx.outbox_worker.processed_count}",
                )

            ui.label("Business Applications").classes("text-lg font-semibold text-slate-800 mt-2")
            if not visible_mods:
                empty_state(
                    "lock",
                    "No modules assigned",
                    "Your roles do not yet grant access to any enabled module.",
                )
            else:
                with ui.grid(columns=3).classes("w-full gap-4"):
                    for manifest in visible_mods:
                        with (
                            ui.card()
                            .classes(
                                "p-5 cursor-pointer hover:shadow-md transition-shadow "
                                "border border-slate-200"
                            )
                            .on("click", lambda r=manifest.route_prefix: ui.navigate.to(r))
                        ):
                            with ui.row().classes("items-center gap-3 mb-2"):
                                ui.icon(manifest.icon, size="md").classes("text-indigo-600")
                                ui.label(manifest.label).classes("text-lg font-semibold")
                            ui.label(
                                manifest.description or f"Module mounted at {manifest.route_prefix}"
                            ).classes("text-sm text-slate-500 min-h-[40px]")
                            with ui.row().classes("items-center justify-between w-full mt-3"):
                                status_badge(manifest.route_prefix, color="slate-2").classes(
                                    "text-slate-700"
                                )
                                ui.icon("arrow_forward", size="xs").classes("text-slate-400")

    @ui.page("/admin/modules")
    async def admin_modules_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        if not has_permission(user.permissions, "core:module:read", is_superuser=user.is_superuser):
            ui.label("403 — Missing permission: core:module:read").classes("p-6 text-red-600")
            return
        tenant_name = await get_tenant_name(user.tenant_id)
        rows = [
            {
                "name": m.name,
                "label": m.label,
                "route": m.route_prefix,
                "permissions": len(m.permissions),
                "subscribers": len(m.event_subscribers),
            }
            for m in ctx.registry.modules
        ]
        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Module Registry",
            active_route="/admin/modules",
        ):
            data_table(
                columns=[
                    {"name": "name", "label": "Key", "field": "name", "align": "left"},
                    {"name": "label", "label": "Label", "field": "label", "align": "left"},
                    {"name": "route", "label": "Route Prefix", "field": "route", "align": "left"},
                    {
                        "name": "permissions",
                        "label": "Permissions",
                        "field": "permissions",
                        "align": "right",
                    },
                    {
                        "name": "subscribers",
                        "label": "Subscribers",
                        "field": "subscribers",
                        "align": "right",
                    },
                ],
                rows=rows,
                row_key="name",
            )

    @ui.page("/admin/events")
    async def admin_events_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        if not has_permission(user.permissions, "core:event:read", is_superuser=user.is_superuser):
            ui.label("403 — Missing permission: core:event:read").classes("p-6 text-red-600")
            return
        tenant_name = await get_tenant_name(user.tenant_id)
        pg = get_postgres_manager()
        async with pg.session() as session:
            result = await session.execute(
                select(OutboxEvent).order_by(OutboxEvent.occurred_at.desc()).limit(50)
            )
            events = list(result.scalars().all())
        rows = [
            {
                "id": str(e.id),
                "event_type": e.event_type,
                "aggregate": f"{e.aggregate_type}:{str(e.aggregate_id)[:8]}",
                "status": "published" if e.published_at else "pending",
                "attempts": e.attempts,
                "occurred_at": e.occurred_at.isoformat(timespec="seconds"),
            }
            for e in events
        ]
        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Outbox & Events",
            active_route="/admin/events",
        ):
            with ui.row().classes("items-center justify-between w-full"):
                status_badge(
                    "Worker Running" if ctx.outbox_worker.is_running else "Worker Stopped",
                    color="positive" if ctx.outbox_worker.is_running else "warning",
                )

                async def _flush_now() -> None:
                    pub, fail = await ctx.outbox_worker.process_once()
                    notify_success(f"Processed batch: {pub} published, {fail} failed.")
                    ui.navigate.to("/admin/events")

                ui.button("Process Pending Batch", icon="play_arrow", on_click=_flush_now)

            if not rows:
                empty_state("bolt", "No outbox events yet", "Domain events will appear here.")
            else:
                data_table(
                    columns=[
                        {
                            "name": "event_type",
                            "label": "Event",
                            "field": "event_type",
                            "align": "left",
                        },
                        {
                            "name": "aggregate",
                            "label": "Aggregate",
                            "field": "aggregate",
                            "align": "left",
                        },
                        {"name": "status", "label": "Status", "field": "status", "align": "left"},
                        {
                            "name": "attempts",
                            "label": "Attempts",
                            "field": "attempts",
                            "align": "right",
                        },
                        {
                            "name": "occurred_at",
                            "label": "Occurred",
                            "field": "occurred_at",
                            "align": "left",
                        },
                    ],
                    rows=rows,
                )

    @ui.page("/admin/audit")
    async def admin_audit_page() -> None:
        user = await get_current_ui_user()
        if user is None:
            ui.navigate.to("/login")
            return
        if not has_permission(user.permissions, "core:audit:read", is_superuser=user.is_superuser):
            ui.label("403 — Missing permission: core:audit:read").classes("p-6 text-red-600")
            return
        tenant_name = await get_tenant_name(user.tenant_id)
        entries = await AuditService().list_recent(limit=50)
        rows = [
            {
                "id": str(entry.id),
                "module": entry.module,
                "action": entry.action,
                "actor": entry.actor_email or "system",
                "summary": entry.summary,
                "occurred_at": entry.occurred_at.isoformat(timespec="seconds"),
            }
            for entry in entries
        ]
        with render_shell(
            ctx=ctx,
            user=user,
            tenant_name=tenant_name,
            title="Audit Log (MongoDB)",
            active_route="/admin/audit",
        ):

            async def _download_zstd() -> None:
                blob = await AuditService().export_recent_zstd(limit=500)
                ui.download(blob, filename="coreloom-audit-export.jsonl.zst")

            with ui.row().classes("justify-end w-full"):
                ui.button(
                    "Export .jsonl.zst",
                    icon="download",
                    on_click=_download_zstd,
                ).props("outline")

            if not rows:
                empty_state(
                    "history",
                    "No audit entries yet",
                    "Actions across Coreloom modules will record bounded snapshots here.",
                )
            else:
                data_table(
                    columns=[
                        {"name": "module", "label": "Module", "field": "module", "align": "left"},
                        {"name": "action", "label": "Action", "field": "action", "align": "left"},
                        {"name": "actor", "label": "Actor", "field": "actor", "align": "left"},
                        {
                            "name": "summary",
                            "label": "Summary",
                            "field": "summary",
                            "align": "left",
                        },
                        {
                            "name": "occurred_at",
                            "label": "Occurred",
                            "field": "occurred_at",
                            "align": "left",
                        },
                    ],
                    rows=rows,
                )

    # Register placeholder routes for enabled modules that do not yet expose custom UI in Phase 2
    for manifest in ctx.registry.modules:
        if manifest.register_ui is not None:
            continue

        def _make_placeholder(m: ModuleManifest) -> None:
            @ui.page(m.route_prefix)
            async def _module_placeholder() -> None:
                user = await get_current_ui_user()
                if user is None:
                    ui.navigate.to("/login")
                    return
                if not can_access_module(
                    user.permissions,
                    m.name,
                    m.permissions,
                    is_superuser=user.is_superuser,
                ):
                    ui.label(f"403 — Access denied to module '{m.name}'").classes(
                        "p-6 text-red-600"
                    )
                    return
                tenant_name = await get_tenant_name(user.tenant_id)
                with render_shell(
                    ctx=ctx,
                    user=user,
                    tenant_name=tenant_name,
                    title=m.label,
                    active_route=m.route_prefix,
                ):
                    empty_state(
                        m.icon,
                        f"{m.label} module mounted",
                        f"Manifest loaded at {m.route_prefix}. Domain workflows arrive in Phase 3.",
                    )

        _make_placeholder(manifest)
