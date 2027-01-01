"""Unit tests for configuration, UUIDv7 conventions, and module manifests."""

from __future__ import annotations

import uuid

from core.config import Settings
from core.events import DomainEvent
from modules.accounting.manifest import MANIFEST as ACCOUNTING_MANIFEST
from modules.master_data.manifest import MANIFEST as MASTER_DATA_MANIFEST


def test_settings_builds_psycopg_async_dsn() -> None:
    cfg = Settings(
        _env_file=None,  # type: ignore[call-arg]
        postgres_user="coreloom",
        postgres_password="p@ss word",
        postgres_host="127.0.0.1",
        postgres_port=5432,
        postgres_db="coreloom_test",
    )
    assert (
        cfg.postgres_dsn == "postgresql+psycopg://coreloom:p%40ss+word@127.0.0.1:5432/coreloom_test"
    )


def test_settings_database_url_override() -> None:
    override = "postgresql+psycopg://u:p@db.internal:5433/custom"
    cfg = Settings(_env_file=None, database_url=override)  # type: ignore[call-arg]
    assert cfg.postgres_dsn == override


def test_domain_event_uses_uuid7() -> None:
    event = DomainEvent(
        event_type="master_data.item.created",
        aggregate_type="item",
        aggregate_id=uuid.uuid7(),
        payload={"sku": "SKU-001"},
    )
    assert event.event_id.version == 7
    assert event.aggregate_id.version == 7


def test_module_manifests_have_expected_metadata() -> None:
    assert MASTER_DATA_MANIFEST.name == "master_data"
    assert MASTER_DATA_MANIFEST.route_prefix == "/master-data"
    assert ACCOUNTING_MANIFEST.name == "accounting"
    assert ACCOUNTING_MANIFEST.route_prefix == "/accounting"
    assert "master_data.item.created" in ACCOUNTING_MANIFEST.event_subscribers
