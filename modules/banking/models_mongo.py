"""Beanie / MongoDB documents owned exclusively by the banking module."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class BankAccountMetadataDocument(UUID7Document):
    """Flexible routing metadata, notes, and tags per bank account in MongoDB."""

    bank_account_id: uuid.UUID
    tenant_id: uuid.UUID
    routing_ref: str = ""
    notes: str = ""
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "bnk_account_metadata"
        indexes: tuple[str, ...] = ("bank_account_id", "tenant_id")


class BankStatementImportDocument(UUID7Document):
    """Audit record of each imported CSV statement batch in MongoDB."""

    tenant_id: uuid.UUID
    bank_account_id: uuid.UUID
    filename: str
    content_sha256: str
    total_rows: int
    imported_count: int
    skipped_duplicates: int
    sample_rows: list[dict[str, Any]] = Field(default_factory=list)
    imported_by: uuid.UUID | None = None
    imported_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "bnk_statement_imports"
        indexes: tuple[str, ...] = ("tenant_id", "bank_account_id", "content_sha256")
