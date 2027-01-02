"""Unit tests for master_data and accounting Pydantic schemas and event wiring."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.accounting.schemas import JournalEntryCreate, JournalLineInput
from modules.accounting.services import (
    default_account_for_item_type,
    default_control_account_for_partner,
)
from modules.master_data.schemas import ItemCreate, PartnerCreate


def test_item_and_partner_schemas_normalize_codes() -> None:
    item = ItemCreate(
        sku=" sku-100 ",
        name="  Mechanical Keyboard ",
        base_price=Decimal("129.95"),
        currency=" usd ",
        attributes={"switch": "tactile", "wireless": True},
        tags=["hardware", "featured"],
    )
    assert item.sku == "SKU-100"
    assert item.name == "Mechanical Keyboard"
    assert item.currency == "USD"

    partner = PartnerCreate(code=" cust-01 ", name="  Acme Corp ", partner_type="customer")
    assert partner.code == "CUST-01"
    assert partner.name == "Acme Corp"


def test_journal_entry_enforces_double_entry_balance() -> None:
    balanced = JournalEntryCreate(
        entry_number=" je-0001 ",
        description="Cash sale",
        lines=[
            JournalLineInput(account_code="1000", debit=Decimal("250.00")),
            JournalLineInput(account_code="4000", credit=Decimal("250.00")),
        ],
    )
    assert balanced.entry_number == "JE-0001"

    with pytest.raises(ValidationError, match="Unbalanced journal entry"):
        JournalEntryCreate(
            entry_number="JE-0002",
            description="Bad entry",
            lines=[
                JournalLineInput(account_code="1000", debit=Decimal("250.00")),
                JournalLineInput(account_code="4000", credit=Decimal("200.00")),
            ],
        )

    with pytest.raises(ValidationError, match="both debit and credit"):
        JournalLineInput(account_code="1000", debit=Decimal("10.00"), credit=Decimal("10.00"))

    with pytest.raises(ValidationError, match="either a debit or a credit"):
        JournalLineInput(account_code="1000")


def test_default_account_mapping_helpers() -> None:
    assert default_account_for_item_type("product") == "4000"
    assert default_account_for_item_type("service") == "4100"
    assert default_control_account_for_partner("customer") == "1200"
    assert default_control_account_for_partner("vendor") == "2000"
    assert default_control_account_for_partner("both") == "1200"


def test_accounting_subscribers_bind_strictly() -> None:
    registry = ModuleRegistry()
    registry.discover_and_load(["master_data", "accounting", "sales"])
    bus = EventBus()
    bound = registry.bind_event_subscribers(bus, strict=True)
    assert bound == 18
    subs = bus.subscriber_map()
    assert "master_data.item.created" in subs
    assert "master_data.partner.created" in subs
    assert "sales.order.invoiced" in subs
    assert len(subs["master_data.item.created"]) == 2
    assert len(subs["master_data.partner.created"]) == 2
