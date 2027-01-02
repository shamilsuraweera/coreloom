"""Domain event subscribers for the reporting module."""

from __future__ import annotations

from core.events import DomainEvent
from modules.reporting.services import ReportingService

__all__ = ["handle_journal_posted"]


async def handle_journal_posted(event: DomainEvent) -> None:
    """Ingest posted journal entries into MongoDB CQRS financial statement read models."""
    await ReportingService().ingest_journal_posted(event)
