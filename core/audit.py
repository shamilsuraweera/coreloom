"""Bounded MongoDB audit log snapshots with Python 3.14 `compression.zstd` exports."""

from __future__ import annotations

import compression.zstd as zstd
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from core.config import get_settings
from core.database.mongo import UUID7Document


def bound_snapshot(
    snapshot: dict[str, Any] | None,
    *,
    max_bytes: int | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Ensure audit snapshots stored in MongoDB stay strictly size-bounded.

    Returns `(possibly_truncated_snapshot, was_truncated)`.
    """
    if snapshot is None:
        return None, False

    limit = max_bytes if max_bytes is not None else get_settings().audit_max_snapshot_bytes
    encoded = json.dumps(snapshot, default=str, separators=(",", ":")).encode("utf-8")
    if len(encoded) <= limit:
        return snapshot, False

    preview_bytes = encoded[: max(limit - 128, 64)]
    preview = preview_bytes.decode("utf-8", errors="ignore")
    return {
        "_truncated": True,
        "_original_bytes": len(encoded),
        "_preview": preview,
    }, True


class AuditLogDocument(UUID7Document):
    """Immutable bounded audit entry stored in MongoDB."""

    tenant_id: uuid.UUID | None = None
    actor_id: uuid.UUID | None = None
    actor_email: str | None = None
    module: str
    action: str
    resource_type: str
    resource_id: str | None = None
    summary: str = ""
    before_snapshot: dict[str, Any] | None = None
    after_snapshot: dict[str, Any] | None = None
    snapshot_truncated: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "core_audit_logs"
        indexes: tuple[str, ...] = ("module", "action", "resource_type", "occurred_at", "tenant_id")


def export_audit_logs_zstd(records: Sequence[BaseModel | dict[str, Any]]) -> bytes:
    """Serialize audit entries as JSON lines and compress with stdlib Zstandard."""
    lines = [
        json.dumps(
            record.model_dump(mode="json") if isinstance(record, BaseModel) else record,
            default=str,
            separators=(",", ":"),
        )
        for record in records
    ]
    payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    return zstd.compress(payload)


def decompress_audit_export_zstd(compressed_blob: bytes) -> list[dict[str, Any]]:
    """Decompress a Zstandard audit export back into structured records."""
    raw = zstd.decompress(compressed_blob).decode("utf-8").strip()
    if not raw:
        return []
    return [json.loads(line) for line in raw.splitlines()]


class AuditService:
    """High-level audit logging API writing bounded snapshots to MongoDB."""

    async def record(
        self,
        *,
        module: str,
        action: str,
        resource_type: str,
        resource_id: str | uuid.UUID | None = None,
        summary: str = "",
        tenant_id: uuid.UUID | None = None,
        actor_id: uuid.UUID | None = None,
        actor_email: str | None = None,
        before_snapshot: dict[str, Any] | None = None,
        after_snapshot: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditLogDocument:
        """Persist a bounded audit snapshot document to MongoDB."""
        bounded_before, before_trunc = bound_snapshot(before_snapshot)
        bounded_after, after_trunc = bound_snapshot(after_snapshot)
        doc = AuditLogDocument(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_email=actor_email,
            module=module,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id is not None else None,
            summary=summary,
            before_snapshot=bounded_before,
            after_snapshot=bounded_after,
            snapshot_truncated=before_trunc or after_trunc,
            metadata=metadata or {},
        )
        await doc.insert()
        return doc

    async def list_recent(
        self,
        *,
        limit: int = 50,
        module: str | None = None,
    ) -> list[AuditLogDocument]:
        """Return most recent audit entries ordered newest-first."""
        query = AuditLogDocument.find({"module": module}) if module else AuditLogDocument.find_all()
        return await query.sort("-occurred_at").limit(limit).to_list()

    async def export_recent_zstd(
        self,
        *,
        limit: int = 500,
        module: str | None = None,
    ) -> bytes:
        """Export recent audit entries as a Zstandard-compressed JSONL archive."""
        entries = await self.list_recent(limit=limit, module=module)
        return export_audit_logs_zstd(entries)
