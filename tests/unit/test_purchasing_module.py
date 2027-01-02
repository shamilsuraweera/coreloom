"""Unit tests for purchasing schemas and full 7-module subscriber wiring."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.purchasing.manifest import MANIFEST
from modules.purchasing.schemas import PurchaseOrderCreate, PurchaseOrderLineInput


def test_purchase_order_schema_normalizes_and_computes_total() -> None:
    line = PurchaseOrderLineInput(
        item_id=uuid.uuid7(),
        sku=" raw-001 ",
        item_name="  Aluminum Sheet ",
        item_type="product",
        quantity=Decimal("5.00"),
        unit_cost=Decimal("40.00"),
    )
    assert line.sku == "RAW-001"
    assert line.item_name == "Aluminum Sheet"
    assert line.line_total == Decimal("200.00")

    po = PurchaseOrderCreate(
        po_number=" po-0010 ",
        vendor_id=uuid.uuid7(),
        vendor_code=" vend-1 ",
        vendor_name="  Metal Supply ",
        currency=" usd ",
        lines=[line],
    )
    assert po.po_number == "PO-0010"
    assert po.vendor_code == "VEND-1"
    assert po.currency == "USD"


def test_purchase_order_line_rejects_non_positive_qty() -> None:
    with pytest.raises(ValidationError):
        PurchaseOrderLineInput(
            item_id=uuid.uuid7(),
            sku="RAW-1",
            item_name="Part",
            quantity=Decimal("0.00"),
            unit_cost=Decimal("10.00"),
        )


def test_purchasing_manifest_and_full_7_module_subscribers() -> None:
    assert MANIFEST.name == "purchasing"
    assert MANIFEST.route_prefix == "/purchasing"
    assert "purchasing:order:receive" in MANIFEST.permissions
    assert "purchasing:order:bill" in MANIFEST.permissions

    registry = ModuleRegistry()
    registry.discover_and_load(
        ["master_data", "accounting", "sales", "crm", "inventory", "expenses", "purchasing"]
    )
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 28
    subs = bus.subscriber_map()
    assert len(subs["master_data.item.created"]) == 4
    assert len(subs["master_data.partner.created"]) == 5
    assert "purchasing.order.received" in subs
    assert "purchasing.order.billed" in subs
