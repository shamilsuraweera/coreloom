"""Domain services for bank accounts, statement import, matching, adjustments & reconciliation."""

from __future__ import annotations

import csv
import hashlib
import io
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import cast

from core.audit import AuditService
from core.auth import AuthenticatedUser
from core.database import PostgresManager
from core.events import DomainEvent, enqueue_event
from modules.banking.models_mongo import BankAccountMetadataDocument
from modules.banking.models_pg import (
    BankAccount,
    BankLedgerMovement,
    BankReconciliationSession,
    BankStatementLine,
)
from modules.banking.repositories import (
    BankAccountRepository,
    BankingMongoRepository,
    BankLedgerMovementRepository,
    BankReconciliationSessionRepository,
    BankStatementLineRepository,
)
from modules.banking.schemas import (
    AutoMatchResult,
    BankAccountCreate,
    BankAccountRead,
    BankAdjustmentCreate,
    BankLedgerMovementRead,
    BankReconciliationSummary,
    BankStatementLineRead,
    LedgerMovementStatus,
    MatchPairRequest,
    MatchSuggestion,
    ReconciliationSessionCreate,
    ReconciliationSessionRead,
    ReconciliationSessionStatus,
    StatementImportResult,
    StatementLineImportInput,
    StatementLineStatus,
)

BANK_ADJUSTMENT_POSTED = "banking.adjustment.posted"
ZERO = Decimal("0.00")


def _to_account_read(
    account: BankAccount, meta: BankAccountMetadataDocument | None
) -> BankAccountRead:
    return BankAccountRead(
        id=account.id,
        tenant_id=account.tenant_id,
        account_code=account.account_code,
        name=account.name,
        institution=account.institution,
        account_number_last4=account.account_number_last4,
        gl_account_code=account.gl_account_code,
        currency=account.currency,
        opening_balance=account.opening_balance,
        is_active=account.is_active,
        routing_ref=meta.routing_ref if meta else "",
        notes=meta.notes if meta else "",
        tags=list(meta.tags) if meta else [],
        created_at=account.created_at,
    )


def _to_line_read(line: BankStatementLine) -> BankStatementLineRead:
    return BankStatementLineRead(
        id=line.id,
        tenant_id=line.tenant_id,
        bank_account_id=line.bank_account_id,
        external_ref=line.external_ref,
        txn_date=line.txn_date,
        description=line.description,
        amount=line.amount,
        balance_after=line.balance_after,
        status=cast(StatementLineStatus, line.status),
        matched_entry_number=line.matched_entry_number,
        matched_at=line.matched_at,
        created_at=line.created_at,
    )


def _to_movement_read(mov: BankLedgerMovement) -> BankLedgerMovementRead:
    return BankLedgerMovementRead(
        id=mov.id,
        tenant_id=mov.tenant_id,
        entry_number=mov.entry_number,
        entry_date=mov.entry_date,
        gl_account_code=mov.gl_account_code,
        description=mov.description,
        reference=mov.reference,
        amount=mov.amount,
        source_event_id=mov.source_event_id,
        status=cast(LedgerMovementStatus, mov.status),
        matched_statement_line_id=mov.matched_statement_line_id,
        matched_at=mov.matched_at,
    )


def _to_session_read(rec: BankReconciliationSession) -> ReconciliationSessionRead:
    return ReconciliationSessionRead(
        id=rec.id,
        tenant_id=rec.tenant_id,
        bank_account_id=rec.bank_account_id,
        session_number=rec.session_number,
        statement_date=rec.statement_date,
        statement_ending_balance=rec.statement_ending_balance,
        book_balance=rec.book_balance,
        reconciled_balance=rec.reconciled_balance,
        difference=rec.difference,
        status=cast(ReconciliationSessionStatus, rec.status),
        notes=rec.notes,
        closed_at=rec.closed_at,
        created_at=rec.created_at,
    )


def parse_statement_csv(csv_content: str) -> list[StatementLineImportInput]:
    """Parse CSV statement rows with case-insensitive headers into validated inputs.

    Required headers: `date` (or `txn_date`), `description`, `amount`.
    Optional headers: `external_ref` (or `ref`/`reference`), `balance_after` (or `balance`).
    """
    cleaned = csv_content.lstrip("\ufeff").strip()
    if not cleaned:
        raise ValueError("CSV content is empty.")
    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise ValueError("CSV file is missing a header row.")

    header_map = {h.strip().lower(): h for h in reader.fieldnames if h}
    date_col = header_map.get("date") or header_map.get("txn_date")
    desc_col = header_map.get("description") or header_map.get("memo")
    amt_col = header_map.get("amount")
    ref_col = header_map.get("external_ref") or header_map.get("ref") or header_map.get("reference")
    bal_col = header_map.get("balance_after") or header_map.get("balance")

    if not date_col or not desc_col or not amt_col:
        raise ValueError("CSV must contain 'date', 'description', and 'amount' columns.")

    parsed: list[StatementLineImportInput] = []
    seen_fallback_counts: dict[str, int] = {}
    for idx, row in enumerate(reader, start=1):
        raw_date = (row.get(date_col) or "").strip()
        raw_desc = (row.get(desc_col) or "").strip()
        raw_amt = (row.get(amt_col) or "").strip().replace(",", "")
        if not raw_date and not raw_desc and not raw_amt:
            continue
        try:
            txn_date = date.fromisoformat(raw_date)
        except ValueError as exc:
            raise ValueError(f"Row {idx}: invalid ISO date '{raw_date}'.") from exc
        try:
            amount = Decimal(raw_amt).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Row {idx}: invalid amount '{raw_amt}'.") from exc

        bal_after: Decimal | None = None
        if bal_col and (row.get(bal_col) or "").strip():
            raw_bal = (row.get(bal_col) or "").strip().replace(",", "")
            try:
                bal_after = Decimal(raw_bal).quantize(Decimal("0.01"))
            except (InvalidOperation, ValueError) as exc:
                raise ValueError(f"Row {idx}: invalid balance '{raw_bal}'.") from exc

        ext_ref = (row.get(ref_col) or "").strip() if ref_col else ""
        if not ext_ref:
            base_sig = f"{txn_date.isoformat()}|{raw_desc}|{amount:.2f}"
            occ = seen_fallback_counts.get(base_sig, 0) + 1
            seen_fallback_counts[base_sig] = occ
            digest = hashlib.sha256(f"{base_sig}|{occ}".encode()).hexdigest()[:16]
            ext_ref = f"AUTO-{digest}"

        parsed.append(
            StatementLineImportInput(
                external_ref=ext_ref,
                txn_date=txn_date,
                description=raw_desc or f"Statement row {idx}",
                amount=amount,
                balance_after=bal_after,
            )
        )
    if not parsed:
        raise ValueError("CSV contains no valid transaction rows.")
    return parsed


def compute_match_suggestions(
    lines: list[BankStatementLineRead],
    movements: list[BankLedgerMovementRead],
    *,
    max_date_diff_days: int = 14,
) -> list[MatchSuggestion]:
    """Score exact-amount unmatched statement lines against unmatched ledger movements."""
    unmatched_lines = [ln for ln in lines if ln.status == "unmatched"]
    unmatched_movs = [m for m in movements if m.status == "unmatched"]
    suggestions: list[MatchSuggestion] = []
    for ln in unmatched_lines:
        ln_desc_low = ln.description.lower()
        for mov in unmatched_movs:
            if ln.amount != mov.amount:
                continue
            date_diff = abs((ln.txn_date - mov.entry_date).days)
            if date_diff > max_date_diff_days:
                continue
            score = 100 - min(date_diff * 3, 45)
            ref_low = mov.reference.lower()
            entry_low = mov.entry_number.lower()
            if (ref_low and ref_low in ln_desc_low) or (entry_low and entry_low in ln_desc_low):
                score = min(100, score + 15)
            suggestions.append(
                MatchSuggestion(
                    statement_line_id=ln.id,
                    ledger_movement_id=mov.id,
                    amount=ln.amount,
                    date_diff_days=date_diff,
                    score=score,
                    statement_description=ln.description,
                    entry_number=mov.entry_number,
                )
            )
    suggestions.sort(key=lambda s: (-s.score, s.date_diff_days, s.entry_number))
    return suggestions


class BankingService:
    """Manages bank accounts, CSV statement imports, matching, adjustments & reconciliation."""

    def __init__(self, pg_manager: PostgresManager) -> None:
        self._pg = pg_manager
        self._mongo = BankingMongoRepository()
        self._audit = AuditService()

    async def create_account(
        self,
        *,
        tenant_id: uuid.UUID,
        data: BankAccountCreate,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> BankAccountRead:
        async with self._pg.session() as session, session.begin():
            account = BankAccount(
                tenant_id=tenant_id,
                account_code=data.account_code,
                name=data.name,
                institution=data.institution,
                account_number_last4=data.account_number_last4,
                gl_account_code=data.gl_account_code,
                currency=data.currency,
                opening_balance=data.opening_balance,
                is_active=True,
                created_by=actor.user_id if actor else None,
            )
            await BankAccountRepository(session).add(account)

        meta = await self._mongo.upsert_account_metadata(
            tenant_id=tenant_id,
            bank_account_id=account.id,
            routing_ref=data.routing_ref,
            notes=data.notes,
            tags=data.tags,
            metadata=data.metadata,
        )

        if record_audit:
            await self._audit.record(
                module="banking",
                action="account.created",
                resource_type="bank_account",
                resource_id=account.id,
                summary=f"Created bank account {account.account_code} ({account.name})",
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "account_code": account.account_code,
                    "gl_account_code": account.gl_account_code,
                    "opening_balance": str(account.opening_balance),
                },
            )
        return _to_account_read(account, meta)

    async def list_accounts(self, tenant_id: uuid.UUID) -> list[BankAccountRead]:
        async with self._pg.session() as session:
            accounts = await BankAccountRepository(session).list_for_tenant(tenant_id)
        metas = await self._mongo.get_metadata_by_account_ids([a.id for a in accounts])
        return [_to_account_read(a, metas.get(a.id)) for a in accounts]

    async def import_statement_lines(
        self,
        *,
        tenant_id: uuid.UUID,
        bank_account_id: uuid.UUID,
        filename: str,
        lines: list[StatementLineImportInput],
        content_sha256: str = "",
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> StatementImportResult:
        """Idempotently import bank statement lines deduplicated by `external_ref`."""
        digest = (
            content_sha256
            or hashlib.sha256(
                "|".join(f"{ln.external_ref}:{ln.txn_date}:{ln.amount}" for ln in lines).encode()
            ).hexdigest()
        )

        async with self._pg.session() as session, session.begin():
            account = await BankAccountRepository(session).get_by_id(tenant_id, bank_account_id)
            if account is None:
                raise LookupError(f"Bank account '{bank_account_id}' not found.")
            line_repo = BankStatementLineRepository(session)
            refs = [ln.external_ref for ln in lines if ln.external_ref]
            existing = await line_repo.existing_external_refs(bank_account_id, refs)

            imported_count = 0
            skipped = 0
            seen_batch: set[str] = set()
            for idx, ln in enumerate(lines, start=1):
                ext_ref = ln.external_ref or f"AUTO-{digest[:12]}-{idx}"
                if ext_ref in existing or ext_ref in seen_batch:
                    skipped += 1
                    continue
                seen_batch.add(ext_ref)
                await line_repo.add(
                    BankStatementLine(
                        tenant_id=tenant_id,
                        bank_account_id=bank_account_id,
                        external_ref=ext_ref,
                        txn_date=ln.txn_date,
                        description=ln.description,
                        amount=ln.amount,
                        balance_after=ln.balance_after,
                        status="unmatched",
                        created_by=actor.user_id if actor else None,
                    )
                )
                imported_count += 1

        batch_doc = await self._mongo.record_statement_import(
            tenant_id=tenant_id,
            bank_account_id=bank_account_id,
            filename=filename,
            content_sha256=digest,
            total_rows=len(lines),
            imported_count=imported_count,
            skipped_duplicates=skipped,
            sample_rows=[
                {
                    "txn_date": ln.txn_date.isoformat(),
                    "description": ln.description,
                    "amount": str(ln.amount),
                    "external_ref": ln.external_ref,
                }
                for ln in lines[:10]
            ],
            imported_by=actor.user_id if actor else None,
        )

        if record_audit:
            await self._audit.record(
                module="banking",
                action="statement.imported",
                resource_type="bank_account",
                resource_id=bank_account_id,
                summary=(
                    f"Imported {imported_count} statement line(s) from {filename} "
                    f"({skipped} skipped)"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "filename": filename,
                    "total_rows": len(lines),
                    "imported_count": imported_count,
                    "skipped_duplicates": skipped,
                },
            )

        return StatementImportResult(
            batch_id=batch_doc.id,
            bank_account_id=bank_account_id,
            filename=filename,
            total_rows=len(lines),
            imported_count=imported_count,
            skipped_duplicates=skipped,
            imported_at=batch_doc.imported_at,
        )

    async def import_statement_csv(
        self,
        *,
        tenant_id: uuid.UUID,
        bank_account_id: uuid.UUID,
        filename: str,
        csv_content: str,
        actor: AuthenticatedUser | None = None,
    ) -> StatementImportResult:
        lines = parse_statement_csv(csv_content)
        digest = hashlib.sha256(csv_content.encode("utf-8")).hexdigest()
        return await self.import_statement_lines(
            tenant_id=tenant_id,
            bank_account_id=bank_account_id,
            filename=filename,
            lines=lines,
            content_sha256=digest,
            actor=actor,
        )

    async def ingest_journal_posted(self, event: DomainEvent) -> None:
        """Idempotently capture cash/bank GL lines from `accounting.journal.posted`."""
        p = event.payload
        tenant_id = event.tenant_id or uuid.UUID(str(p["tenant_id"]))
        entry_number = str(p["entry_number"])
        entry_date = (
            date.fromisoformat(str(p["entry_date"])) if p.get("entry_date") else date.today()
        )
        description = str(p.get("description", ""))
        reference = str(p.get("reference", ""))
        raw_lines = p.get("lines") or []

        async with self._pg.session() as session, session.begin():
            tracked_gls = await BankAccountRepository(session).tracked_gl_codes(tenant_id)
            net_by_gl: dict[str, Decimal] = {}
            for line in raw_lines:
                code = str(line.get("account_code", "")).strip().upper()
                if code not in tracked_gls:
                    continue
                dr = Decimal(str(line.get("debit", "0.00")))
                cr = Decimal(str(line.get("credit", "0.00")))
                net_by_gl[code] = (net_by_gl.get(code, ZERO) + (dr - cr)).quantize(Decimal("0.01"))

            mov_repo = BankLedgerMovementRepository(session)
            for gl_code, amount in net_by_gl.items():
                if amount == ZERO:
                    continue
                if (
                    await mov_repo.get_by_event_and_gl(tenant_id, event.event_id, gl_code)
                    is not None
                ):
                    continue
                await mov_repo.add(
                    BankLedgerMovement(
                        tenant_id=tenant_id,
                        entry_number=entry_number,
                        entry_date=entry_date,
                        gl_account_code=gl_code,
                        description=description,
                        reference=reference,
                        amount=amount,
                        source_event_id=event.event_id,
                        status="unmatched",
                    )
                )

    async def match_pair(
        self,
        *,
        tenant_id: uuid.UUID,
        pair: MatchPairRequest,
        actor: AuthenticatedUser | None = None,
        record_audit: bool = True,
    ) -> tuple[BankStatementLineRead, BankLedgerMovementRead]:
        """Atomically reconcile one bank statement line with one matching GL cash movement."""
        now = datetime.now(UTC)
        async with self._pg.session() as session, session.begin():
            line = await BankStatementLineRepository(session).get_by_id(
                tenant_id, pair.statement_line_id, for_update=True
            )
            mov = await BankLedgerMovementRepository(session).get_by_id(
                tenant_id, pair.ledger_movement_id, for_update=True
            )
            if line is None:
                raise LookupError(f"Statement line '{pair.statement_line_id}' not found.")
            if mov is None:
                raise LookupError(f"Ledger movement '{pair.ledger_movement_id}' not found.")
            if line.status != "unmatched":
                raise ValueError(f"Statement line is already '{line.status}'.")
            if mov.status != "unmatched":
                raise ValueError(f"Ledger movement '{mov.entry_number}' is already reconciled.")
            if line.amount != mov.amount:
                raise ValueError(
                    f"Amount mismatch: statement ({line.amount}) != ledger ({mov.amount})."
                )

            line.status = "reconciled"
            line.matched_entry_number = mov.entry_number
            line.matched_at = now
            mov.status = "reconciled"
            mov.matched_statement_line_id = line.id
            mov.matched_at = now
            await session.flush()

        if record_audit:
            await self._audit.record(
                module="banking",
                action="statement.matched",
                resource_type="bank_statement_line",
                resource_id=line.id,
                summary=(
                    f"Matched statement line {line.external_ref} ({line.amount:.2f}) "
                    f"to journal {mov.entry_number}"
                ),
                tenant_id=tenant_id,
                actor_id=actor.user_id if actor else None,
                actor_email=actor.email if actor else None,
                after_snapshot={
                    "entry_number": mov.entry_number,
                    "amount": str(line.amount),
                    "status": "reconciled",
                },
            )
        return _to_line_read(line), _to_movement_read(mov)

    async def unmatch_line(
        self,
        *,
        tenant_id: uuid.UUID,
        statement_line_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
    ) -> BankStatementLineRead:
        """Undo a reconciliation match, returning both statement line and movement to unmatched."""
        async with self._pg.session() as session, session.begin():
            line = await BankStatementLineRepository(session).get_by_id(
                tenant_id, statement_line_id, for_update=True
            )
            if line is None:
                raise LookupError(f"Statement line '{statement_line_id}' not found.")
            if line.status != "reconciled":
                raise ValueError(f"Only reconciled lines can be unmatched (got '{line.status}').")

            account = await BankAccountRepository(session).get_by_id(
                tenant_id, line.bank_account_id
            )
            if account is not None:
                movs = await BankLedgerMovementRepository(session).list_for_gl(
                    tenant_id, account.gl_account_code, limit=500
                )
                for mov in movs:
                    if mov.matched_statement_line_id == line.id:
                        mov.status = "unmatched"
                        mov.matched_statement_line_id = None
                        mov.matched_at = None

            line.status = "unmatched"
            line.matched_entry_number = None
            line.matched_at = None
            await session.flush()

        if actor:
            await self._audit.record(
                module="banking",
                action="statement.unmatched",
                resource_type="bank_statement_line",
                resource_id=line.id,
                summary=f"Unmatched statement line {line.external_ref}",
                tenant_id=tenant_id,
                actor_id=actor.user_id,
                actor_email=actor.email,
            )
        return _to_line_read(line)

    async def auto_match(
        self,
        *,
        tenant_id: uuid.UUID,
        bank_account_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
    ) -> AutoMatchResult:
        """Automatically match high-confidence exact-amount 1-to-1 statement/ledger pairs."""
        lines = await self.list_statement_lines(tenant_id, bank_account_id)
        account = await self.get_account(tenant_id, bank_account_id)
        movements = await self.list_ledger_movements(tenant_id, account.gl_account_code)
        suggestions = compute_match_suggestions(lines, movements)

        used_lines: set[uuid.UUID] = set()
        used_movs: set[uuid.UUID] = set()
        matched: list[MatchPairRequest] = []
        for s in suggestions:
            if s.statement_line_id in used_lines or s.ledger_movement_id in used_movs:
                continue
            pair = MatchPairRequest(
                statement_line_id=s.statement_line_id,
                ledger_movement_id=s.ledger_movement_id,
            )
            await self.match_pair(tenant_id=tenant_id, pair=pair, actor=actor)
            used_lines.add(s.statement_line_id)
            used_movs.add(s.ledger_movement_id)
            matched.append(pair)
        return AutoMatchResult(matched_count=len(matched), matched_pairs=matched)

    async def post_adjustment_from_line(
        self,
        *,
        tenant_id: uuid.UUID,
        data: BankAdjustmentCreate,
        actor: AuthenticatedUser | None = None,
        notify: bool = True,
    ) -> BankStatementLineRead:
        """Emit `banking.adjustment.posted` for an unmatched statement line (fee / interest)."""
        async with self._pg.session() as session, session.begin():
            line = await BankStatementLineRepository(session).get_by_id(
                tenant_id, data.statement_line_id, for_update=True
            )
            if line is None:
                raise LookupError(f"Statement line '{data.statement_line_id}' not found.")
            if line.status != "unmatched":
                raise ValueError(
                    f"Only unmatched statement lines can generate adjustments ('{line.status}')."
                )
            account = await BankAccountRepository(session).get_by_id(
                tenant_id, line.bank_account_id
            )
            if account is None:
                raise LookupError("Parent bank account not found.")

            is_outflow = line.amount < ZERO
            direction = "outflow" if is_outflow else "inflow"
            abs_amount = abs(line.amount).quantize(Decimal("0.01"))
            default_offset = "5000" if is_outflow else "4100"
            offset_gl = data.offset_account_code or default_offset
            memo = data.memo or line.description

            await enqueue_event(
                session,
                DomainEvent(
                    event_type=BANK_ADJUSTMENT_POSTED,
                    aggregate_type="bank_statement_line",
                    aggregate_id=line.id,
                    tenant_id=tenant_id,
                    payload={
                        "statement_line_id": str(line.id),
                        "tenant_id": str(tenant_id),
                        "bank_account_code": account.account_code,
                        "gl_account_code": account.gl_account_code,
                        "offset_account_code": offset_gl,
                        "direction": direction,
                        "amount": str(abs_amount),
                        "txn_date": line.txn_date.isoformat(),
                        "external_ref": line.external_ref,
                        "description": memo,
                        "currency": account.currency,
                    },
                ),
                notify=notify,
            )

        await self._audit.record(
            module="banking",
            action="adjustment.posted",
            resource_type="bank_statement_line",
            resource_id=line.id,
            summary=(
                f"Posted bank {direction} adjustment {abs_amount:.2f} "
                f"({offset_gl}) for {line.external_ref}"
            ),
            tenant_id=tenant_id,
            actor_id=actor.user_id if actor else None,
            actor_email=actor.email if actor else None,
        )
        return _to_line_read(line)

    async def ignore_line(
        self,
        *,
        tenant_id: uuid.UUID,
        statement_line_id: uuid.UUID,
        actor: AuthenticatedUser | None = None,
    ) -> BankStatementLineRead:
        async with self._pg.session() as session, session.begin():
            line = await BankStatementLineRepository(session).get_by_id(
                tenant_id, statement_line_id, for_update=True
            )
            if line is None:
                raise LookupError(f"Statement line '{statement_line_id}' not found.")
            if line.status != "unmatched":
                raise ValueError(f"Only unmatched lines can be ignored (got '{line.status}').")
            line.status = "ignored"
            await session.flush()

        if actor:
            await self._audit.record(
                module="banking",
                action="statement.ignored",
                resource_type="bank_statement_line",
                resource_id=line.id,
                summary=f"Ignored statement line {line.external_ref}",
                tenant_id=tenant_id,
                actor_id=actor.user_id,
                actor_email=actor.email,
            )
        return _to_line_read(line)

    async def get_account(
        self, tenant_id: uuid.UUID, bank_account_id: uuid.UUID
    ) -> BankAccountRead:
        async with self._pg.session() as session:
            account = await BankAccountRepository(session).get_by_id(tenant_id, bank_account_id)
            if account is None:
                raise LookupError(f"Bank account '{bank_account_id}' not found.")
        metas = await self._mongo.get_metadata_by_account_ids([account.id])
        return _to_account_read(account, metas.get(account.id))

    async def list_statement_lines(
        self, tenant_id: uuid.UUID, bank_account_id: uuid.UUID, *, limit: int = 300
    ) -> list[BankStatementLineRead]:
        async with self._pg.session() as session:
            rows = await BankStatementLineRepository(session).list_for_account(
                tenant_id, bank_account_id, limit=limit
            )
        return [_to_line_read(r) for r in rows]

    async def list_ledger_movements(
        self, tenant_id: uuid.UUID, gl_account_code: str = "1000", *, limit: int = 300
    ) -> list[BankLedgerMovementRead]:
        async with self._pg.session() as session:
            rows = await BankLedgerMovementRepository(session).list_for_gl(
                tenant_id, gl_account_code.strip().upper(), limit=limit
            )
        return [_to_movement_read(r) for r in rows]

    async def get_reconciliation_summary(
        self,
        tenant_id: uuid.UUID,
        bank_account_id: uuid.UUID,
        *,
        statement_ending_balance: Decimal | None = None,
    ) -> BankReconciliationSummary:
        account = await self.get_account(tenant_id, bank_account_id)
        lines = await self.list_statement_lines(tenant_id, bank_account_id)
        movements = await self.list_ledger_movements(tenant_id, account.gl_account_code)

        reconciled_lines = [ln for ln in lines if ln.status == "reconciled"]
        unmatched_lines = [ln for ln in lines if ln.status == "unmatched"]
        unmatched_movs = [m for m in movements if m.status == "unmatched"]

        reconciled_delta = sum((ln.amount for ln in reconciled_lines), ZERO)
        reconciled_balance = (account.opening_balance + reconciled_delta).quantize(Decimal("0.01"))
        book_delta = sum((m.amount for m in movements), ZERO)
        book_balance = (account.opening_balance + book_delta).quantize(Decimal("0.01"))
        unmatched_stmt_total = sum((ln.amount for ln in unmatched_lines), ZERO)
        unmatched_book_total = sum((m.amount for m in unmatched_movs), ZERO)

        stmt_ending = (
            statement_ending_balance.quantize(Decimal("0.01"))
            if statement_ending_balance is not None
            else (
                account.opening_balance
                + sum((ln.amount for ln in lines if ln.status != "ignored"), ZERO)
            ).quantize(Decimal("0.01"))
        )
        difference = (stmt_ending - reconciled_balance).quantize(Decimal("0.01"))

        return BankReconciliationSummary(
            bank_account_id=account.id,
            account_code=account.account_code,
            gl_account_code=account.gl_account_code,
            currency=account.currency,
            opening_balance=account.opening_balance,
            statement_ending_balance=stmt_ending,
            reconciled_balance=reconciled_balance,
            book_balance=book_balance,
            unmatched_statement_total=unmatched_stmt_total,
            unmatched_book_total=unmatched_book_total,
            difference=difference,
            unmatched_statement_count=len(unmatched_lines),
            unmatched_book_count=len(unmatched_movs),
            reconciled_pair_count=len(reconciled_lines),
        )

    async def close_reconciliation_session(
        self,
        *,
        tenant_id: uuid.UUID,
        bank_account_id: uuid.UUID,
        data: ReconciliationSessionCreate,
        actor: AuthenticatedUser | None = None,
    ) -> ReconciliationSessionRead:
        """Persist a signed-off reconciliation snapshot for the bank account."""
        summary = await self.get_reconciliation_summary(
            tenant_id,
            bank_account_id,
            statement_ending_balance=data.statement_ending_balance,
        )
        now = datetime.now(UTC)
        async with self._pg.session() as session, session.begin():
            repo = BankReconciliationSessionRepository(session)
            seq = await repo.count_for_tenant(tenant_id) + 1
            session_number = f"REC-{data.statement_date.strftime('%Y%m')}-{seq:04d}"
            rec = BankReconciliationSession(
                tenant_id=tenant_id,
                bank_account_id=bank_account_id,
                session_number=session_number,
                statement_date=data.statement_date,
                statement_ending_balance=summary.statement_ending_balance,
                book_balance=summary.book_balance,
                reconciled_balance=summary.reconciled_balance,
                difference=summary.difference,
                status="closed",
                notes=data.notes.strip(),
                closed_at=now,
                closed_by=actor.user_id if actor else None,
            )
            await repo.add(rec)

        await self._audit.record(
            module="banking",
            action="reconciliation.closed",
            resource_type="bank_reconciliation_session",
            resource_id=rec.id,
            summary=(f"Closed reconciliation {rec.session_number} (diff: {rec.difference:.2f})"),
            tenant_id=tenant_id,
            actor_id=actor.user_id if actor else None,
            actor_email=actor.email if actor else None,
            after_snapshot={
                "statement_ending_balance": str(rec.statement_ending_balance),
                "reconciled_balance": str(rec.reconciled_balance),
                "difference": str(rec.difference),
            },
        )
        return _to_session_read(rec)

    async def list_sessions(
        self, tenant_id: uuid.UUID, bank_account_id: uuid.UUID
    ) -> list[ReconciliationSessionRead]:
        async with self._pg.session() as session:
            rows = await BankReconciliationSessionRepository(session).list_for_account(
                tenant_id, bank_account_id
            )
        return [_to_session_read(r) for r in rows]
