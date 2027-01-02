"""Unit tests for customer_invoices schemas, aging helper, and full 11-module wiring."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.customer_invoices.manifest import MANIFEST
from modules.customer_invoices.schemas import CustomerInvoiceCreate, CustomerInvoicePaymentInput
from modules.customer_invoices.services import _compute_aging


def test_customer_invoice_schema_normalizes_and_computes_total() -> None:
    invoice = CustomerInvoiceCreate(
        invoice_number=" cinv-0001 ",
        customer_code=" cust-1 ",
        customer_name="  Acme Corp ",
        revenue_account_code=" 4100 ",
        amount=Decimal("600.00"),
        tax_amount=Decimal("60.00"),
        currency=" usd ",
    )
    assert invoice.invoice_number == "CINV-0001"
    assert invoice.customer_code == "CUST-1"
    assert invoice.customer_name == "Acme Corp"
    assert invoice.revenue_account_code == "4100"
    assert invoice.currency == "USD"
    assert invoice.total_amount == Decimal("660.00")

    default_rev = CustomerInvoiceCreate(
        invoice_number="CINV-0002",
        amount=Decimal("100.00"),
    )
    assert default_rev.revenue_account_code == "4000"

    with pytest.raises(ValidationError):
        CustomerInvoicePaymentInput(amount=Decimal("0.00"))

    with pytest.raises(ValidationError):
        CustomerInvoicePaymentInput(amount=Decimal("-10.00"))


def test_customer_invoice_aging_buckets() -> None:
    today = date.today()
    assert _compute_aging("paid", today - timedelta(days=45)) == (False, "paid")
    assert _compute_aging("void", today - timedelta(days=45)) == (False, "void")
    assert _compute_aging("draft", today - timedelta(days=5)) == (False, "draft")
    assert _compute_aging("open", today + timedelta(days=10)) == (False, "current")
    assert _compute_aging("open", today - timedelta(days=12)) == (True, "1-30d")
    assert _compute_aging("partially_paid", today - timedelta(days=45)) == (True, "31-60d")
    assert _compute_aging("open", today - timedelta(days=90)) == (True, "60+d")


def test_customer_invoices_manifest_and_full_11_module_subscribers() -> None:
    assert MANIFEST.name == "customer_invoices"
    assert MANIFEST.route_prefix == "/customer-invoices"
    assert "customer_invoices:invoice:read" in MANIFEST.permissions
    assert "customer_invoices:invoice:write" in MANIFEST.permissions
    assert "customer_invoices:invoice:post" in MANIFEST.permissions
    assert "customer_invoices:invoice:pay" in MANIFEST.permissions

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
        ]
    )
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 42
    subs = bus.subscriber_map()
    assert "customer_invoices.invoice.posted" in subs
    assert "customer_invoices.invoice.paid" in subs
    assert len(subs["master_data.partner.created"]) == 8
    assert len(subs["sales.order.invoiced"]) == 5
    assert len(subs["sales.order.paid"]) == 2
    assert len(subs["credit_bills.bill.issued"]) == 3
