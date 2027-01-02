"""Unit tests for credit_bills schemas and full 8-module subscriber wiring."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.credit_bills.manifest import MANIFEST
from modules.credit_bills.schemas import CreditBillCreate


def test_credit_bill_schema_normalizes_and_computes_total() -> None:
    bill = CreditBillCreate(
        credit_number=" cb-0001 ",
        bill_type="vendor_credit",
        partner_code=" vend-1 ",
        partner_name="  Supplier Co ",
        reference_doc=" po-0001 ",
        reason="  Damaged unit credit ",
        amount=Decimal("50.00"),
        tax_amount=Decimal("5.00"),
        currency=" usd ",
    )
    assert bill.credit_number == "CB-0001"
    assert bill.partner_code == "VEND-1"
    assert bill.reference_doc == "PO-0001"
    assert bill.reason == "Damaged unit credit"
    assert bill.currency == "USD"
    assert bill.total_amount == Decimal("55.00")


def test_credit_bill_rejects_non_positive_amount() -> None:
    with pytest.raises(ValidationError):
        CreditBillCreate(
            credit_number="CB-BAD",
            reason="Zero amount",
            amount=Decimal("0.00"),
        )


def test_credit_bills_manifest_and_full_8_module_subscribers() -> None:
    assert MANIFEST.name == "credit_bills"
    assert MANIFEST.route_prefix == "/credit-bills"
    assert "credit_bills:bill:issue" in MANIFEST.permissions
    assert "credit_bills:bill:refund" in MANIFEST.permissions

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
        ]
    )
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 28
    subs = bus.subscriber_map()
    assert "credit_bills.bill.issued" in subs
    assert "credit_bills.bill.refunded" in subs
    assert len(subs["master_data.partner.created"]) == 6
