"""Async MongoDB 9 connection manager using PyMongo Async and Beanie ODM."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from beanie import Document, init_beanie
from pydantic import Field
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from core.config import Settings, get_settings


class UUID7Document(Document):
    """Base Beanie document using Python 3.14 native UUIDv7 identifiers."""

    id: uuid.UUID = Field(default_factory=uuid.uuid7)  # type: ignore[assignment]
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class MongoManager:
    """Manages the PyMongo Async client pool and Beanie initialization."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._client: AsyncMongoClient[dict[str, Any]] | None = None
        self._db: AsyncDatabase[dict[str, Any]] | None = None

    @property
    def client(self) -> AsyncMongoClient[dict[str, Any]]:
        if self._client is None:
            raise RuntimeError("MongoManager is not initialized. Call init() first.")
        return self._client

    @property
    def db(self) -> AsyncDatabase[dict[str, Any]]:
        if self._db is None:
            raise RuntimeError("MongoManager is not initialized. Call init() first.")
        return self._db

    async def init(self, document_models: Sequence[type[Document]] | None = None) -> None:
        """Create the PyMongo Async client pool and optionally initialize Beanie."""
        if self._client is None:
            self._client = AsyncMongoClient(
                self._settings.mongo_uri,
                maxPoolSize=self._settings.mongo_max_pool_size,
                minPoolSize=self._settings.mongo_min_pool_size,
                uuidRepresentation="standard",
            )
            self._db = self._client[self._settings.mongo_db]
        if document_models:
            await init_beanie(
                database=self._db,
                document_models=list(document_models),
            )

    async def close(self) -> None:
        """Close the MongoDB client pool."""
        if self._client is not None:
            await self._client.close()
            self._client = None
            self._db = None

    async def ping(self) -> dict[str, Any]:
        """Verify MongoDB connectivity via the ping command."""
        return await self.db.command("ping")


@lru_cache(maxsize=1)
def get_mongo_manager() -> MongoManager:
    """Return the process-wide MongoManager singleton."""
    return MongoManager()
