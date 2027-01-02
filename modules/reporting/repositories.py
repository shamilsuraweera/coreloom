"""MongoDB repositories scoped strictly to reporting CQRS projections."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from modules.reporting.models_mongo import (
    AccountBalanceProjectionDocument,
    ProcessedJournalEventDocument,
)


class ReportingRepository:
    """Idempotent MongoDB storage for journal feed and running GL account balances."""

    async def record_journal_event_if_new(
        self,
        *,
        event_id: uuid.UUID,
        tenant_id: uuid.UUID,
        entry_number: str,
        entry_date: str,
        description: str,
        total_debit: str,
        total_credit: str,
        lines: list[dict[str, Any]],
    ) -> bool:
        """Persist event once; return False if already ingested (idempotency guard)."""
        existing = await ProcessedJournalEventDocument.find_one({"event_id": event_id})
        if existing is not None:
            return False
        doc = ProcessedJournalEventDocument(
            event_id=event_id,
            tenant_id=tenant_id,
            entry_number=entry_number,
            entry_date=entry_date,
            description=description,
            total_debit=total_debit,
            total_credit=total_credit,
            lines=lines,
        )
        await doc.insert()
        return True

    async def apply_line_delta(
        self,
        *,
        tenant_id: uuid.UUID,
        account_code: str,
        account_name: str,
        account_type: str,
        debit_delta: Decimal,
        credit_delta: Decimal,
        event_id: uuid.UUID,
    ) -> AccountBalanceProjectionDocument:
        now = datetime.now(UTC)
        doc = await AccountBalanceProjectionDocument.find_one(
            {"tenant_id": tenant_id, "account_code": account_code}
        )
        if doc is None:
            doc = AccountBalanceProjectionDocument(
                tenant_id=tenant_id,
                account_code=account_code,
                account_name=account_name,
                account_type=account_type,
                total_debit=f"{debit_delta.quantize(Decimal('0.01'))}",
                total_credit=f"{credit_delta.quantize(Decimal('0.01'))}",
                last_event_id=event_id,
                updated_at=now,
            )
            await doc.insert()
        else:
            new_dr = (Decimal(doc.total_debit) + debit_delta).quantize(Decimal("0.01"))
            new_cr = (Decimal(doc.total_credit) + credit_delta).quantize(Decimal("0.01"))
            doc.account_name = account_name
            doc.account_type = account_type
            doc.total_debit = str(new_dr)
            doc.total_credit = str(new_cr)
            doc.last_event_id = event_id
            doc.updated_at = now
            await doc.save()
        return doc

    async def list_account_balances(
        self, tenant_id: uuid.UUID
    ) -> list[AccountBalanceProjectionDocument]:
        return (
            await AccountBalanceProjectionDocument.find({"tenant_id": tenant_id})
            .sort("account_code")
            .to_list()
        )

    async def list_journal_events(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[ProcessedJournalEventDocument]:
        return (
            await ProcessedJournalEventDocument.find({"tenant_id": tenant_id})
            .sort("-recorded_at")
            .limit(limit)
            .to_list()
        )
