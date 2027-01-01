"""FastAPI + NiceGUI application entrypoint (expanded in Phase 2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from nicegui import ui

from core.config import get_settings
from core.database import get_mongo_manager, get_postgres_manager


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize and cleanly shut down database connection pools."""
    pg = get_postgres_manager()
    mongo = get_mongo_manager()
    pg.init()
    await mongo.init()
    try:
        yield
    finally:
        await mongo.close()
        await pg.close()


def create_app() -> FastAPI:
    """Construct the FastAPI host app mounted with NiceGUI."""
    settings = get_settings()
    app = FastAPI(title=settings.app_name, lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "app": settings.app_name}

    @ui.page("/")
    def index() -> None:
        ui.label(f"{settings.app_name} — Phase 1 Foundations Ready").classes("text-h5 q-pa-md")

    ui.run_with(app, title=settings.app_name, storage_secret=settings.secret_key)
    return app


app = create_app()
