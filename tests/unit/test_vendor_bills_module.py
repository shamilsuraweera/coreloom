"""Unit tests for vendor_bills schemas, aging helper, and full 9-module wiring."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.vendor_bills.manifest import MANIFEST
from modules.vendor_bills.schemas import VendorBillCreate, VendorBillPaymentInput
from modules.vendor_bills.services import _compute_aging


def test_vendor_bill_schema_normalizes_and_computes_total() -> None:
    bill = VendorBillCreate(
        bill_number=" vb-0001 ",
        vendor_invoice_ref=" inv-999 ",
        vendor_code=" vend-1 ",
        vendor_name="  Landlord LLC ",
        amount=Decimal("500.00"),
        tax_amount=Decimal("50.00"),
        currency=" usd ",
    )
    assert bill.bill_number == "VB-0001"
    assert bill.vendor_invoice_ref == "INV-999"
    assert bill.vendor_code == "VEND-1"
    assert bill.currency == "USD"
    assert bill.total_amount == Decimal("550.00")

    with pytest.raises(ValidationError):
        VendorBillPaymentInput(amount=Decimal("0.00"))


def test_vendor_bill_aging_buckets() -> None:
    today = date.today()
    assert _compute_aging("paid", today - timedelta(days=45)) == (False, "paid")
    assert _compute_aging("draft", today - timedelta(days=5)) == (False, "draft")
    assert _compute_aging("open", today + timedelta(days=10)) == (False, "current")
    assert _compute_aging("open", today - timedelta(days=12)) == (True, "1-30d")
    assert _compute_aging("partially_paid", today - timedelta(days=45)) == (True, "31-60d")
    assert _compute_aging("open", today - timedelta(days=90)) == (True, "60+d")


def test_vendor_bills_manifest_and_full_9_module_subscribers() -> None:
    assert MANIFEST.name == "vendor_bills"
    assert MANIFEST.route_prefix == "/vendor-bills"
    assert "vendor_bills:bill:post" in MANIFEST.permissions
    assert "vendor_bills:bill:pay" in MANIFEST.permissions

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
        ]
    )
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 37
    subs = bus.subscriber_map()
    assert "vendor_bills.bill.posted" in subs
    assert "vendor_bills.bill.paid" in subs
    assert len(subs["master_data.partner.created"]) == 7
