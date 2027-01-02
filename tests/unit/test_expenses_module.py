"""Unit tests for expenses schemas and full 6-module subscriber wiring."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.expenses.manifest import MANIFEST
from modules.expenses.schemas import CategoryCreate, ExpenseCreate, ExpenseRejectInput


def test_expense_schemas_normalize_and_calculate_total() -> None:
    cat = CategoryCreate(code=" travel ", name="  Travel & Lodging ", gl_account_code=" 5000 ")
    assert cat.code == "TRAVEL"
    assert cat.name == "Travel & Lodging"
    assert cat.gl_account_code == "5000"

    exp = ExpenseCreate(
        expense_number=" exp-0001 ",
        category_id=uuid.uuid7(),
        description="  Flight to conference ",
        amount=Decimal("400.00"),
        tax_amount=Decimal("40.00"),
        currency=" usd ",
        vendor_code=" vend-1 ",
    )
    assert exp.expense_number == "EXP-0001"
    assert exp.description == "Flight to conference"
    assert exp.currency == "USD"
    assert exp.vendor_code == "VEND-1"
    assert exp.total_amount == Decimal("440.00")


def test_expense_validation_rejects_bad_amounts_and_empty_reason() -> None:
    with pytest.raises(ValidationError):
        ExpenseCreate(
            expense_number="EXP-BAD",
            category_id=uuid.uuid7(),
            description="Zero amount",
            amount=Decimal("0.00"),
        )
    with pytest.raises(ValidationError):
        ExpenseCreate(
            expense_number="EXP-NEG",
            category_id=uuid.uuid7(),
            description="Negative tax",
            amount=Decimal("10.00"),
            tax_amount=Decimal("-1.00"),
        )
    with pytest.raises(ValidationError):
        ExpenseRejectInput(reason="   ")


def test_expenses_manifest_and_full_6_module_subscribers() -> None:
    assert MANIFEST.name == "expenses"
    assert MANIFEST.route_prefix == "/expenses"
    assert "expenses:expense:approve" in MANIFEST.permissions
    assert "expenses:expense:pay" in MANIFEST.permissions
    assert "master_data.partner.created" in MANIFEST.event_subscribers

    registry = ModuleRegistry()
    registry.discover_and_load(
        ["master_data", "accounting", "sales", "crm", "inventory", "expenses"]
    )
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 24
    subs = bus.subscriber_map()
    assert len(subs["master_data.partner.created"]) == 4
    assert "expenses.expense.approved" in subs
    assert "expenses.expense.paid" in subs
