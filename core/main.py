"""FastAPI + NiceGUI application entrypoint wiring kernel, DB pools, auth, and outbox."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from nicegui import ui
from pydantic import BaseModel

from core.audit import AuditLogDocument
from core.auth import (
    AuthenticatedUser,
    AuthService,
    create_session_token,
    to_authenticated_user,
    verify_session_token,
)
from core.config import get_settings
from core.database import get_mongo_manager, get_postgres_manager
from core.events import EventBus, OutboxRelayWorker
from core.kernel import ModuleRegistry
from core.rbac import can_access_module
from core.ui.shell import CoreContext, register_core_pages

SESSION_COOKIE_NAME = "coreloom_session"


class LoginRequest(BaseModel):
    email: str
    password: str


async def get_current_api_user(request: Request) -> AuthenticatedUser:
    """FastAPI dependency validating the signed session cookie or Bearer token."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    verified = verify_session_token(token)
    if verified is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")

    user_id, _tenant_id = verified
    pg = get_postgres_manager()
    async with pg.session() as session:
        user = await AuthService(session).get_user_by_id(user_id)
        if user is None or not user.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive user")
        return to_authenticated_user(user)


def create_app() -> FastAPI:
    """Construct the FastAPI host app mounted with NiceGUI and enabled modules."""
    settings = get_settings()
    registry = ModuleRegistry()
    registry.discover_and_load(settings.enabled_modules)
    registry.collect_pg_models()

    event_bus = EventBus()
    registry.bind_event_subscribers(event_bus, strict=False)

    pg = get_postgres_manager()
    mongo = get_mongo_manager()
    outbox_worker = OutboxRelayWorker(pg, event_bus, settings)
    core_ctx = CoreContext(registry=registry, event_bus=event_bus, outbox_worker=outbox_worker)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        pg.init()
        mongo_docs = [AuditLogDocument, *registry.collect_mongo_documents()]
        await mongo.init(document_models=mongo_docs)
        if settings.outbox_worker_enabled:
            await outbox_worker.start()
        try:
            yield
        finally:
            await outbox_worker.stop()
            await mongo.close()
            await pg.close()

    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.state.registry = registry
    app.state.event_bus = event_bus
    app.state.outbox_worker = outbox_worker

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "app": settings.app_name,
            "enabled_modules": [m.name for m in registry.modules],
            "outbox_worker_running": outbox_worker.is_running,
        }

    @app.post("/api/auth/login")
    async def api_login(payload: LoginRequest, response: Response) -> dict[str, object]:
        async with pg.session() as session:
            user = await AuthService(session).authenticate(payload.email, payload.password)
            if user is None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid email or password",
                )
            token = create_session_token(user.id, user.tenant_id)
            response.set_cookie(
                key=SESSION_COOKIE_NAME,
                value=token,
                httponly=True,
                samesite="lax",
                max_age=settings.session_max_age_seconds,
            )
            return {
                "user_id": str(user.id),
                "email": user.email,
                "full_name": user.full_name,
                "tenant_id": str(user.tenant_id),
                "access_token": token,
            }

    @app.post("/api/auth/logout")
    async def api_logout(response: Response) -> dict[str, str]:
        response.delete_cookie(SESSION_COOKIE_NAME)
        return {"status": "signed_out"}

    @app.get("/api/auth/me")
    async def api_me(
        user: Annotated[AuthenticatedUser, Depends(get_current_api_user)],
    ) -> dict[str, object]:
        return {
            "user_id": str(user.user_id),
            "tenant_id": str(user.tenant_id),
            "email": user.email,
            "full_name": user.full_name,
            "is_superuser": user.is_superuser,
            "permissions": sorted(user.permissions),
        }

    @app.get("/api/modules")
    async def api_modules(
        user: Annotated[AuthenticatedUser, Depends(get_current_api_user)],
    ) -> list[dict[str, object]]:
        return [
            {
                "name": m.name,
                "label": m.label,
                "icon": m.icon,
                "route_prefix": m.route_prefix,
                "description": m.description,
                "permissions": list(m.permissions),
            }
            for m in registry.modules
            if can_access_module(
                user.permissions,
                m.name,
                m.permissions,
                is_superuser=user.is_superuser,
            )
        ]

    registry.register_routes(app)
    register_core_pages(core_ctx)
    registry.register_ui(core_ctx)

    ui.run_with(app, title=settings.app_name, storage_secret=settings.secret_key)
    return app


app = create_app()
