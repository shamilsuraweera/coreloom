"""PostgreSQL & MongoDB repositories owned exclusively by the banking module."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.banking.models_mongo import (
    BankAccountMetadataDocument,
    BankStatementImportDocument,
)
from modules.banking.models_pg import (
    BankAccount,
    BankLedgerMovement,
    BankReconciliationSession,
    BankStatementLine,
)


class BankAccountRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, account: BankAccount) -> BankAccount:
        self._session.add(account)
        await self._session.flush()
        return account

    async def get_by_id(self, tenant_id: uuid.UUID, account_id: uuid.UUID) -> BankAccount | None:
        stmt = select(BankAccount).where(
            BankAccount.tenant_id == tenant_id, BankAccount.id == account_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_tenant(self, tenant_id: uuid.UUID) -> list[BankAccount]:
        stmt = (
            select(BankAccount)
            .where(BankAccount.tenant_id == tenant_id)
            .order_by(BankAccount.account_code.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def tracked_gl_codes(self, tenant_id: uuid.UUID) -> set[str]:
        stmt = select(BankAccount.gl_account_code).where(BankAccount.tenant_id == tenant_id)
        codes = {row[0] for row in (await self._session.execute(stmt)).all()}
        codes.add("1000")
        return codes


class BankStatementLineRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, line: BankStatementLine) -> BankStatementLine:
        self._session.add(line)
        await self._session.flush()
        return line

    async def get_by_id(
        self, tenant_id: uuid.UUID, line_id: uuid.UUID, *, for_update: bool = False
    ) -> BankStatementLine | None:
        stmt = select(BankStatementLine).where(
            BankStatementLine.tenant_id == tenant_id, BankStatementLine.id == line_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def existing_external_refs(self, bank_account_id: uuid.UUID, refs: list[str]) -> set[str]:
        if not refs:
            return set()
        stmt = select(BankStatementLine.external_ref).where(
            BankStatementLine.bank_account_id == bank_account_id,
            BankStatementLine.external_ref.in_(refs),
        )
        return {row[0] for row in (await self._session.execute(stmt)).all()}

    async def list_for_account(
        self,
        tenant_id: uuid.UUID,
        bank_account_id: uuid.UUID,
        *,
        limit: int = 300,
    ) -> list[BankStatementLine]:
        stmt = (
            select(BankStatementLine)
            .where(
                BankStatementLine.tenant_id == tenant_id,
                BankStatementLine.bank_account_id == bank_account_id,
            )
            .order_by(BankStatementLine.txn_date.desc(), BankStatementLine.created_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class BankLedgerMovementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, movement: BankLedgerMovement) -> BankLedgerMovement:
        self._session.add(movement)
        await self._session.flush()
        return movement

    async def get_by_id(
        self, tenant_id: uuid.UUID, movement_id: uuid.UUID, *, for_update: bool = False
    ) -> BankLedgerMovement | None:
        stmt = select(BankLedgerMovement).where(
            BankLedgerMovement.tenant_id == tenant_id, BankLedgerMovement.id == movement_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_event_and_gl(
        self, tenant_id: uuid.UUID, source_event_id: uuid.UUID, gl_account_code: str
    ) -> BankLedgerMovement | None:
        stmt = select(BankLedgerMovement).where(
            BankLedgerMovement.tenant_id == tenant_id,
            BankLedgerMovement.source_event_id == source_event_id,
            BankLedgerMovement.gl_account_code == gl_account_code,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_gl(
        self, tenant_id: uuid.UUID, gl_account_code: str, *, limit: int = 300
    ) -> list[BankLedgerMovement]:
        stmt = (
            select(BankLedgerMovement)
            .where(
                BankLedgerMovement.tenant_id == tenant_id,
                BankLedgerMovement.gl_account_code == gl_account_code,
            )
            .order_by(BankLedgerMovement.entry_date.desc(), BankLedgerMovement.synced_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class BankReconciliationSessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, rec_session: BankReconciliationSession) -> BankReconciliationSession:
        self._session.add(rec_session)
        await self._session.flush()
        return rec_session

    async def count_for_tenant(self, tenant_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(BankReconciliationSession)
            .where(BankReconciliationSession.tenant_id == tenant_id)
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def list_for_account(
        self, tenant_id: uuid.UUID, bank_account_id: uuid.UUID, *, limit: int = 50
    ) -> list[BankReconciliationSession]:
        stmt = (
            select(BankReconciliationSession)
            .where(
                BankReconciliationSession.tenant_id == tenant_id,
                BankReconciliationSession.bank_account_id == bank_account_id,
            )
            .order_by(BankReconciliationSession.statement_date.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class BankingMongoRepository:
    """Handles flexible bank account metadata & statement import audit docs in MongoDB."""

    async def upsert_account_metadata(
        self,
        *,
        tenant_id: uuid.UUID,
        bank_account_id: uuid.UUID,
        routing_ref: str,
        notes: str,
        tags: list[str],
        metadata: dict[str, object],
    ) -> BankAccountMetadataDocument:
        existing = await BankAccountMetadataDocument.find_one({"bank_account_id": bank_account_id})
        if existing is None:
            doc = BankAccountMetadataDocument(
                bank_account_id=bank_account_id,
                tenant_id=tenant_id,
                routing_ref=routing_ref,
                notes=notes,
                tags=tags,
                metadata=metadata,
            )
            await doc.insert()
            return doc
        existing.routing_ref = routing_ref
        existing.notes = notes
        existing.tags = tags
        existing.metadata = metadata
        await existing.save()
        return existing

    async def get_metadata_by_account_ids(
        self, account_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, BankAccountMetadataDocument]:
        if not account_ids:
            return {}
        docs = await BankAccountMetadataDocument.find(
            {"bank_account_id": {"$in": account_ids}}
        ).to_list()
        return {doc.bank_account_id: doc for doc in docs}

    async def record_statement_import(
        self,
        *,
        tenant_id: uuid.UUID,
        bank_account_id: uuid.UUID,
        filename: str,
        content_sha256: str,
        total_rows: int,
        imported_count: int,
        skipped_duplicates: int,
        sample_rows: list[dict[str, object]],
        imported_by: uuid.UUID | None,
    ) -> BankStatementImportDocument:
        doc = BankStatementImportDocument(
            tenant_id=tenant_id,
            bank_account_id=bank_account_id,
            filename=filename,
            content_sha256=content_sha256,
            total_rows=total_rows,
            imported_count=imported_count,
            skipped_duplicates=skipped_duplicates,
            sample_rows=sample_rows[:10],
            imported_by=imported_by,
        )
        await doc.insert()
        return doc

    async def list_imports(
        self, tenant_id: uuid.UUID, bank_account_id: uuid.UUID, *, limit: int = 25
    ) -> list[BankStatementImportDocument]:
        return (
            await BankStatementImportDocument.find(
                {"tenant_id": tenant_id, "bank_account_id": bank_account_id}
            )
            .sort("-imported_at")
            .limit(limit)
            .to_list()
        )
