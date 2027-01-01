"""Integration tests for Phase 2 outbox relay, auth/RBAC persistence, and Mongo audit log."""

from __future__ import annotations

import uuid

import pytest
from beanie import Document
from sqlalchemy import delete, select

from core.audit import AuditLogDocument, AuditService, decompress_audit_export_zstd
from core.auth import AuthService
from core.config import get_settings
from core.database import MongoManager, PostgresManager
from core.events import DomainEvent, EventBus, OutboxEvent, OutboxRelayWorker, enqueue_event
from core.rbac import Role, sync_permissions
from core.tenant import Tenant


@pytest.mark.integration
async def test_outbox_enqueue_and_relay_worker_roundtrip() -> None:
    settings = get_settings()
    pg = PostgresManager(settings)
    pg.init()
    bus = EventBus()
    delivered: list[DomainEvent] = []

    async def handler(event: DomainEvent) -> None:
        delivered.append(event)

    probe_type = f"core.test.{uuid.uuid7().hex[:8]}"
    bus.subscribe(probe_type, handler)
    worker = OutboxRelayWorker(pg, bus, settings)
    event_id = uuid.uuid7()

    try:
        async with pg.session() as session, session.begin():
            event = DomainEvent(
                event_id=event_id,
                event_type=probe_type,
                aggregate_type="probe",
                aggregate_id=uuid.uuid7(),
                payload={"check": "outbox-ok"},
            )
            await enqueue_event(session, event, notify=False)

        published, failed = await worker.process_once()
        assert published >= 1
        assert failed == 0
        assert any(ev.event_id == event_id for ev in delivered)

        async with pg.session() as session:
            row = (
                await session.execute(select(OutboxEvent).where(OutboxEvent.id == event_id))
            ).scalar_one()
            assert row.published_at is not None
            assert row.attempts == 1
    finally:
        async with pg.session() as session, session.begin():
            await session.execute(delete(OutboxEvent).where(OutboxEvent.id == event_id))
        await pg.close()


@pytest.mark.integration
async def test_auth_rbac_tenant_persistence_roundtrip() -> None:
    settings = get_settings()
    pg = PostgresManager(settings)
    pg.init()
    slug = f"test-{uuid.uuid7().hex[:8]}"
    email = f"user-{uuid.uuid7().hex[:8]}@coreloom.test"
    try:
        async with pg.session() as session, session.begin():
            tenant = Tenant(slug=slug, name="Integration Test Co")
            session.add(tenant)
            await session.flush()

            perms = await sync_permissions(session, ["master_data:item:read"])
            role = Role(
                tenant_id=tenant.id,
                name="Tester",
                description="Test role",
                permissions=perms,
            )
            session.add(role)
            await session.flush()

            auth = AuthService(session)
            user = await auth.create_user(
                tenant_id=tenant.id,
                email=email,
                full_name="Test User",
                password="strong-password-123",
                roles=[role],
            )
            assert user.id.version == 7

            authenticated = await auth.authenticate(email, "strong-password-123")
            assert authenticated is not None
            assert "master_data:item:read" in authenticated.permission_codes
            assert await auth.authenticate(email, "wrong-password") is None

            # Roll back so the test leaves no rows behind
            await session.rollback()
    finally:
        await pg.close()


@pytest.mark.integration
async def test_mongo_audit_service_and_zstd_export() -> None:
    settings = get_settings()
    mongo = MongoManager(settings)
    docs: list[type[Document]] = [AuditLogDocument]
    await mongo.init(document_models=docs)
    probe_module = f"test_audit_{uuid.uuid7().hex[:6]}"
    entry: AuditLogDocument | None = None
    try:
        service = AuditService()
        entry = await service.record(
            module=probe_module,
            action="record.created",
            resource_type="widget",
            resource_id=uuid.uuid7(),
            summary="Created audit probe widget",
            after_snapshot={"status": "active"},
        )
        assert entry.id.version == 7

        recent = await service.list_recent(limit=5, module=probe_module)
        assert len(recent) == 1
        assert recent[0].id == entry.id

        archive = await service.export_recent_zstd(limit=5, module=probe_module)
        decoded = decompress_audit_export_zstd(archive)
        assert len(decoded) == 1
        assert decoded[0]["module"] == probe_module
    finally:
        if entry is not None:
            await entry.delete()
        await mongo.close()
