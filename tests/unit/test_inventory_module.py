"""Unit tests for inventory schemas and full 5-module subscriber wiring."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.inventory.manifest import MANIFEST
from modules.inventory.schemas import StockAdjustInput, StockReceiveInput


def test_inventory_schema_validation_and_normalization() -> None:
    rcv = StockReceiveInput(quantity=Decimal("10.00"), reference="PO-001")
    assert rcv.quantity == Decimal("10.00")

    adj = StockAdjustInput(
        quantity_delta=Decimal("-2.00"),
        reorder_level=Decimal("5.00"),
        warehouse="  wh-west ",
        bin_location="  a1-03 ",
    )
    assert adj.warehouse == "WH-WEST"
    assert adj.bin_location == "A1-03"

    with pytest.raises(ValidationError):
        StockReceiveInput(quantity=Decimal("0.00"))


def test_inventory_manifest_and_full_suite_subscribers() -> None:
    assert MANIFEST.name == "inventory"
    assert MANIFEST.route_prefix == "/inventory"
    assert "inventory:stock:write" in MANIFEST.permissions
    assert "master_data.item.created" in MANIFEST.event_subscribers
    assert "sales.order.invoiced" in MANIFEST.event_subscribers

    registry = ModuleRegistry()
    registry.discover_and_load(["master_data", "accounting", "sales", "crm", "inventory"])
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 24
    subs = bus.subscriber_map()
    assert len(subs["master_data.item.created"]) == 3
    assert len(subs["sales.order.invoiced"]) == 3
