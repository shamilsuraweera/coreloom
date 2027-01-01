"""Integration tests verifying async PostgreSQL 19 and MongoDB 9 connectivity."""

from __future__ import annotations

import uuid

import pytest
from beanie import Document
from pydantic import Field

from core.config import get_settings
from core.database import MongoManager, PostgresManager, UUID7Document


class _ConnectivityProbeDoc(UUID7Document):
    label: str = Field(...)

    class Settings:
        name = "_coreloom_connectivity_probe"


@pytest.mark.integration
async def test_postgres_async_pool_ping() -> None:
    settings = get_settings()
    pg = PostgresManager(settings)
    pg.init()
    try:
        version = await pg.ping()
        assert "PostgreSQL" in version
    finally:
        await pg.close()


@pytest.mark.integration
async def test_mongo_async_pool_ping_and_uuid7_roundtrip() -> None:
    settings = get_settings()
    mongo = MongoManager(settings)
    doc_models: list[type[Document]] = [_ConnectivityProbeDoc]
    await mongo.init(document_models=doc_models)
    try:
        pong = await mongo.ping()
        assert pong.get("ok") == 1.0

        probe = _ConnectivityProbeDoc(label="phase1-probe")
        assert probe.id.version == 7
        await probe.insert()

        loaded = await _ConnectivityProbeDoc.get(probe.id)
        assert loaded is not None
        assert loaded.id == probe.id
        assert isinstance(loaded.id, uuid.UUID)
        assert loaded.label == "phase1-probe"

        await loaded.delete()
        await mongo.db.drop_collection(_ConnectivityProbeDoc.Settings.name)
    finally:
        await mongo.close()
