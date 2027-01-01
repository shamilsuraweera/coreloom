"""Unit tests for Phase 2 core kernel, RBAC, auth helpers, audit zstd, and EventBus."""

from __future__ import annotations

import uuid

import pytest

from core.audit import (
    bound_snapshot,
    decompress_audit_export_zstd,
    export_audit_logs_zstd,
)
from core.auth import (
    create_session_token,
    hash_password,
    verify_password,
    verify_session_token,
)
from core.config import Settings
from core.events import DomainEvent, EventBus
from core.kernel import ModuleManifest, ModuleRegistry
from core.rbac import can_access_module, has_permission, parse_permission_code


def test_module_registry_loads_only_enabled_modules() -> None:
    registry = ModuleRegistry()
    registry.discover_and_load(["master_data"])
    assert [m.name for m in registry.modules] == ["master_data"]
    assert registry.get("accounting") is None
    assert "master_data:item:read" in registry.all_permissions()
    assert "core:module:read" in registry.all_permissions()


def test_module_registry_rejects_duplicate_names() -> None:
    registry = ModuleRegistry()
    manifest = ModuleManifest(name="demo", label="Demo", icon="apps", route_prefix="/demo")
    registry.register(manifest)
    with pytest.raises(ValueError, match="Duplicate module"):
        registry.register(manifest)


def test_module_registry_skips_missing_subscribers_when_non_strict() -> None:
    registry = ModuleRegistry()
    registry.register(
        ModuleManifest(
            name="ghost",
            label="Ghost",
            icon="help",
            route_prefix="/ghost",
            event_subscribers={"ghost.event": "modules.ghost.events.missing_handler"},
        )
    )
    bus = EventBus()
    bound = registry.bind_event_subscribers(bus, strict=False)
    assert bound == 0


def test_rbac_permission_parsing_and_wildcards() -> None:
    assert parse_permission_code("accounting:journal:post") == ("accounting", "journal", "post")
    with pytest.raises(ValueError, match="Invalid permission code"):
        parse_permission_code("bad:code")

    assert has_permission(["accounting:journal:read"], "accounting:journal:read")
    assert not has_permission(["accounting:journal:read"], "accounting:journal:post")
    assert has_permission(["accounting:*"], "accounting:journal:post")
    assert has_permission(["master_data:item:*"], "master_data:item:write")
    assert has_permission([], "accounting:journal:post", is_superuser=True)

    assert can_access_module(["master_data:item:read"], "master_data")
    assert not can_access_module(["master_data:item:read"], "accounting")


def test_argon2_password_hash_and_session_token_roundtrip() -> None:
    hashed = hash_password("s3cr3t-pass!")
    assert hashed != "s3cr3t-pass!"
    assert verify_password("s3cr3t-pass!", hashed)
    assert not verify_password("wrong", hashed)

    cfg = Settings(_env_file=None, secret_key="unit-test-secret-key")  # type: ignore[call-arg]
    uid = uuid.uuid7()
    tid = uuid.uuid7()
    token = create_session_token(uid, tid, settings=cfg)
    assert verify_session_token(token, settings=cfg) == (uid, tid)
    assert verify_session_token(token + "tampered", settings=cfg) is None


def test_audit_snapshot_bounding_and_zstd_export_roundtrip() -> None:
    small, trunc_small = bound_snapshot({"ok": True}, max_bytes=200)
    assert trunc_small is False
    assert small == {"ok": True}

    large, trunc_large = bound_snapshot({"blob": "x" * 2000}, max_bytes=256)
    assert trunc_large is True
    assert large is not None
    assert large["_truncated"] is True

    record = {
        "id": str(uuid.uuid7()),
        "module": "master_data",
        "action": "item.created",
        "resource_type": "item",
        "resource_id": str(uuid.uuid7()),
        "summary": "Created SKU-100",
        "after_snapshot": {"sku": "SKU-100"},
    }
    compressed = export_audit_logs_zstd([record])
    assert isinstance(compressed, bytes)
    restored = decompress_audit_export_zstd(compressed)
    assert len(restored) == 1
    assert restored[0]["summary"] == "Created SKU-100"
    assert restored[0]["after_snapshot"] == {"sku": "SKU-100"}


async def test_event_bus_dispatches_exact_and_wildcard_handlers() -> None:
    bus = EventBus()
    received: list[str] = []

    async def exact_handler(event: DomainEvent) -> None:
        received.append(f"exact:{event.event_type}")

    async def wildcard_handler(event: DomainEvent) -> None:
        received.append(f"wild:{event.event_type}")

    bus.subscribe("master_data.item.created", exact_handler)
    bus.subscribe("*", wildcard_handler)

    event = DomainEvent(
        event_type="master_data.item.created",
        aggregate_type="item",
        aggregate_id=uuid.uuid7(),
        payload={"sku": "SKU-1"},
    )
    count = await bus.publish(event)
    assert count == 2
    assert received == [
        "exact:master_data.item.created",
        "wild:master_data.item.created",
    ]
