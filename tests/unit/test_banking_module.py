"""Unit tests for banking schemas, CSV parsing, match scoring, and full 12-module wiring."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.banking.manifest import MANIFEST
from modules.banking.schemas import (
    BankAccountCreate,
    BankLedgerMovementRead,
    BankStatementLineRead,
    StatementLineImportInput,
)
from modules.banking.services import compute_match_suggestions, parse_statement_csv


def test_bank_account_schema_normalization_and_validation() -> None:
    acc = BankAccountCreate(
        account_code=" bnk-main ",
        name="  Operating Checking ",
        institution=" First Bank ",
        account_number_last4="9876-5432",
        gl_account_code=" 1000 ",
        currency=" usd ",
        opening_balance=Decimal("1000.00"),
    )
    assert acc.account_code == "BNK-MAIN"
    assert acc.name == "Operating Checking"
    assert acc.institution == "First Bank"
    assert acc.account_number_last4 == "5432"
    assert acc.gl_account_code == "1000"
    assert acc.currency == "USD"

    with pytest.raises(ValidationError):
        StatementLineImportInput(
            txn_date=date.today(),
            description="Zero row",
            amount=Decimal("0.00"),
        )


def test_parse_statement_csv_with_headers_and_deterministic_refs() -> None:
    csv_text = (
        "Date,Description,Amount,Balance\n"
        "2027-01-01,Customer Payment,500.00,1500.00\n"
        "2027-01-02,Monthly Fee,-25.00,1475.00\n"
    )
    rows = parse_statement_csv(csv_text)
    assert len(rows) == 2
    assert rows[0].amount == Decimal("500.00")
    assert rows[0].balance_after == Decimal("1500.00")
    assert rows[0].external_ref.startswith("AUTO-")
    assert rows[1].amount == Decimal("-25.00")
    assert rows[0].external_ref != rows[1].external_ref

    # Determinism for idempotent re-imports
    rows_again = parse_statement_csv(csv_text)
    assert rows_again[0].external_ref == rows[0].external_ref
    assert rows_again[1].external_ref == rows[1].external_ref

    with pytest.raises(ValueError, match="columns"):
        parse_statement_csv("foo,bar\n1,2\n")


def test_compute_match_suggestions_scores_exact_amount_and_reference() -> None:
    now = datetime.now(UTC)
    tenant_id = uuid.uuid7()
    acc_id = uuid.uuid7()
    line = BankStatementLineRead(
        id=uuid.uuid7(),
        tenant_id=tenant_id,
        bank_account_id=acc_id,
        external_ref="STMT-1",
        txn_date=date(2027, 1, 5),
        description="Wire CPAY-CI-0001 Acme",
        amount=Decimal("400.00"),
        balance_after=None,
        status="unmatched",
        matched_entry_number=None,
        matched_at=None,
        created_at=now,
    )
    mov = BankLedgerMovementRead(
        id=uuid.uuid7(),
        tenant_id=tenant_id,
        entry_number="CPAY-CI-0001",
        entry_date=date(2027, 1, 4),
        gl_account_code="1000",
        description="Customer Receipt",
        reference="CI-0001",
        amount=Decimal("400.00"),
        source_event_id=uuid.uuid7(),
        status="unmatched",
        matched_statement_line_id=None,
        matched_at=None,
    )
    wrong = mov.model_copy(update={"id": uuid.uuid7(), "amount": Decimal("401.00")})
    suggestions = compute_match_suggestions([line], [mov, wrong])
    assert len(suggestions) == 1
    assert suggestions[0].ledger_movement_id == mov.id
    assert suggestions[0].date_diff_days == 1
    assert suggestions[0].score == 100


def test_banking_manifest_and_full_12_module_subscribers() -> None:
    assert MANIFEST.name == "banking"
    assert MANIFEST.route_prefix == "/banking"
    assert "banking:account:read" in MANIFEST.permissions
    assert "banking:account:write" in MANIFEST.permissions
    assert "banking:statement:import" in MANIFEST.permissions
    assert "banking:reconciliation:reconcile" in MANIFEST.permissions

    registry = ModuleRegistry()
    registry.discover_and_load(
        [
            "master_data",
            "accounting",
            "sales",
            "crm",
            "inventory",
            "expenses",
            "purchasing",
            "credit_bills",
            "vendor_bills",
            "reporting",
            "customer_invoices",
            "banking",
        ]
    )
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 43
    subs = bus.subscriber_map()
    assert "banking.adjustment.posted" in subs
    assert len(subs["accounting.journal.posted"]) == 2
