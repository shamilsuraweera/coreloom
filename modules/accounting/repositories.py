"""Repositories scoped strictly to accounting PostgreSQL and MongoDB models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.accounting.models_mongo import (
    CatalogItemProjectionDocument,
    PartnerLedgerProjectionDocument,
)
from modules.accounting.models_pg import Account, JournalEntry, JournalLine


class AccountRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, account: Account) -> Account:
        self._session.add(account)
        await self._session.flush()
        return account

    async def get_by_codes(self, tenant_id: uuid.UUID, codes: list[str]) -> dict[str, Account]:
        if not codes:
            return {}
        stmt = select(Account).where(Account.tenant_id == tenant_id, Account.code.in_(codes))
        return {acc.code: acc for acc in (await self._session.execute(stmt)).scalars().all()}

    async def list_for_tenant(self, tenant_id: uuid.UUID) -> list[Account]:
        stmt = select(Account).where(Account.tenant_id == tenant_id).order_by(Account.code.asc())
        return list((await self._session.execute(stmt)).scalars().all())


class JournalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: JournalEntry) -> JournalEntry:
        self._session.add(entry)
        await self._session.flush()
        return entry

    async def get_by_entry_number(
        self, tenant_id: uuid.UUID, entry_number: str
    ) -> JournalEntry | None:
        stmt = select(JournalEntry).where(
            JournalEntry.tenant_id == tenant_id,
            JournalEntry.entry_number == entry_number,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(
        self, tenant_id: uuid.UUID, *, limit: int = 100
    ) -> list[JournalEntry]:
        stmt = (
            select(JournalEntry)
            .where(JournalEntry.tenant_id == tenant_id)
            .order_by(JournalEntry.entry_date.desc(), JournalEntry.created_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def trial_balance_rows(
        self, tenant_id: uuid.UUID
    ) -> list[tuple[Account, Decimal, Decimal]]:
        stmt = (
            select(
                Account,
                func.coalesce(func.sum(JournalLine.debit), 0).label("total_debit"),
                func.coalesce(func.sum(JournalLine.credit), 0).label("total_credit"),
            )
            .outerjoin(JournalLine, JournalLine.account_id == Account.id)
            .outerjoin(
                JournalEntry,
                (JournalEntry.id == JournalLine.entry_id) & (JournalEntry.status == "posted"),
            )
            .where(Account.tenant_id == tenant_id)
            .group_by(Account.id)
            .order_by(Account.code.asc())
        )
        result = await self._session.execute(stmt)
        return [(acc, Decimal(str(dr)), Decimal(str(cr))) for acc, dr, cr in result.all()]


class AccountingProjectionRepository:
    """MongoDB repositories for event-synced master data projections."""

    async def upsert_item_projection(
        self,
        *,
        item_id: uuid.UUID,
        tenant_id: uuid.UUID,
        sku: str,
        name: str,
        item_type: str,
        base_price: str,
        currency: str,
        default_account_code: str,
        source_event_id: uuid.UUID,
    ) -> CatalogItemProjectionDocument:
        now = datetime.now(UTC)
        doc = await CatalogItemProjectionDocument.find_one({"item_id": item_id})
        if doc is None:
            doc = CatalogItemProjectionDocument(
                item_id=item_id,
                tenant_id=tenant_id,
                sku=sku,
                name=name,
                item_type=item_type,
                base_price=base_price,
                currency=currency,
                default_account_code=default_account_code,
                source_event_id=source_event_id,
                synced_at=now,
            )
            await doc.insert()
        else:
            doc.sku = sku
            doc.name = name
            doc.item_type = item_type
            doc.base_price = base_price
            doc.currency = currency
            doc.default_account_code = default_account_code
            doc.source_event_id = source_event_id
            doc.synced_at = now
            doc.updated_at = now
            await doc.save()
        return doc

    async def upsert_partner_projection(
        self,
        *,
        partner_id: uuid.UUID,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        partner_type: str,
        default_control_account: str,
        source_event_id: uuid.UUID,
    ) -> PartnerLedgerProjectionDocument:
        now = datetime.now(UTC)
        doc = await PartnerLedgerProjectionDocument.find_one({"partner_id": partner_id})
        if doc is None:
            doc = PartnerLedgerProjectionDocument(
                partner_id=partner_id,
                tenant_id=tenant_id,
                code=code,
                name=name,
                partner_type=partner_type,
                default_control_account=default_control_account,
                source_event_id=source_event_id,
                synced_at=now,
            )
            await doc.insert()
        else:
            doc.code = code
            doc.name = name
            doc.partner_type = partner_type
            doc.default_control_account = default_control_account
            doc.source_event_id = source_event_id
            doc.synced_at = now
            doc.updated_at = now
            await doc.save()
        return doc

    async def list_item_projections(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[CatalogItemProjectionDocument]:
        return (
            await CatalogItemProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .limit(limit)
            .to_list()
        )

    async def list_partner_projections(
        self, tenant_id: uuid.UUID, *, limit: int = 200
    ) -> list[PartnerLedgerProjectionDocument]:
        return (
            await PartnerLedgerProjectionDocument.find({"tenant_id": tenant_id})
            .sort("-synced_at")
            .limit(limit)
            .to_list()
        )
