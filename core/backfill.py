"""Idempotent outbox replay tool for backfilling MongoDB projections of newly enabled modules.

Usage:
    uv run python -m core.backfill
    uv run python -m core.backfill --dry-run
    uv run python -m core.backfill --event-type master_data. --tenant-slug default
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import uuid
from dataclasses import dataclass

from beanie import Document
from sqlalchemy import select

from core.audit import AuditLogDocument
from core.config import get_settings
from core.database import MongoManager, PostgresManager, get_postgres_manager
from core.events import EventBus, OutboxEvent
from core.kernel import ModuleRegistry
from core.tenant import Tenant

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BackfillReport:
    """Summary metrics returned by a backfill replay run."""

    events_matched: int
    handlers_invoked: int
    events_failed: int
    dry_run: bool


async def replay_outbox_events(
    *,
    pg_manager: PostgresManager,
    event_bus: EventBus,
    event_type_prefix: str | None = None,
    tenant_id: uuid.UUID | None = None,
    batch_size: int = 500,
    dry_run: bool = False,
) -> BackfillReport:
    """Chronologically replay stored outbox events through `event_bus` without mutating rows."""
    stmt = select(OutboxEvent).order_by(OutboxEvent.occurred_at.asc(), OutboxEvent.id.asc())
    if event_type_prefix:
        stmt = stmt.where(OutboxEvent.event_type.startswith(event_type_prefix))
    if tenant_id is not None:
        stmt = stmt.where(OutboxEvent.tenant_id == tenant_id)

    matched = 0
    invoked = 0
    failed = 0
    offset = 0

    while True:
        async with pg_manager.session() as session:
            rows = list(
                (await session.execute(stmt.offset(offset).limit(batch_size))).scalars().all()
            )
        if not rows:
            break
        offset += len(rows)

        for row in rows:
            matched += 1
            if dry_run:
                continue
            try:
                invoked += await event_bus.publish(row.to_domain_event())
            except Exception:
                failed += 1
                logger.exception("Backfill failed for event %s (%s)", row.id, row.event_type)

    return BackfillReport(
        events_matched=matched,
        handlers_invoked=invoked,
        events_failed=failed,
        dry_run=dry_run,
    )


async def run_cli(
    *,
    event_type_prefix: str | None = None,
    tenant_slug: str | None = None,
    dry_run: bool = False,
) -> BackfillReport:
    settings = get_settings()
    registry = ModuleRegistry()
    registry.discover_and_load(settings.enabled_modules)
    registry.collect_pg_models()

    bus = EventBus()
    bound = registry.bind_event_subscribers(bus, strict=True)

    pg = get_postgres_manager()
    pg.init()
    mongo = MongoManager(settings)
    docs: list[type[Document]] = [AuditLogDocument, *registry.collect_mongo_documents()]
    await mongo.init(document_models=docs)

    try:
        tenant_id: uuid.UUID | None = None
        if tenant_slug:
            async with pg.session() as session:
                tenant = (
                    await session.execute(select(Tenant).where(Tenant.slug == tenant_slug))
                ).scalar_one_or_none()
            if tenant is None:
                raise SystemExit(f"Tenant slug '{tenant_slug}' not found.")
            tenant_id = tenant.id

        report = await replay_outbox_events(
            pg_manager=pg,
            event_bus=bus,
            event_type_prefix=event_type_prefix,
            tenant_id=tenant_id,
            dry_run=dry_run,
        )
        mode = "DRY RUN" if dry_run else "REPLAY"
        print(
            f"[{mode}] modules={len(registry.modules)} subscribers={bound} "
            f"events_matched={report.events_matched} handlers_invoked={report.handlers_invoked} "
            f"events_failed={report.events_failed}"
        )
        return report
    finally:
        await mongo.close()
        await pg.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Replay historical Coreloom outbox events idempotently to rebuild projections."
    )
    parser.add_argument(
        "--event-type",
        dest="event_type_prefix",
        help="Optional event type prefix filter (e.g. master_data. or sales.order.invoiced).",
    )
    parser.add_argument("--tenant-slug", help="Optional tenant slug filter.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count matching events without invoking subscribers.",
    )
    args = parser.parse_args()
    asyncio.run(
        run_cli(
            event_type_prefix=args.event_type_prefix,
            tenant_slug=args.tenant_slug,
            dry_run=args.dry_run,
        )
    )


if __name__ == "__main__":
    main()
