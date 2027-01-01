"""Unit tests for the sales module schemas and manifest."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from modules.sales.manifest import MANIFEST
from modules.sales.schemas import OrderCreate, OrderLineInput


def test_order_schema_normalizes_and_computes_line_total() -> None:
    line = OrderLineInput(
        item_id=uuid.uuid7(),
        sku=" sku-200 ",
        item_name="  Consulting Pack ",
        item_type="service",
        quantity=Decimal("2.50"),
        unit_price=Decimal("100.00"),
    )
    assert line.sku == "SKU-200"
    assert line.item_name == "Consulting Pack"
    assert line.line_total == Decimal("250.00")

    order = OrderCreate(
        order_number=" so-0010 ",
        customer_id=uuid.uuid7(),
        customer_code=" cust-1 ",
        customer_name="  Acme Ltd ",
        currency=" usd ",
        lines=[line],
    )
    assert order.order_number == "SO-0010"
    assert order.customer_code == "CUST-1"
    assert order.currency == "USD"


def test_order_line_rejects_non_positive_quantity() -> None:
    with pytest.raises(ValidationError):
        OrderLineInput(
            item_id=uuid.uuid7(),
            sku="SKU-1",
            item_name="Widget",
            quantity=Decimal("0.00"),
            unit_price=Decimal("10.00"),
        )


def test_sales_manifest_declares_permissions_and_subscribers() -> None:
    assert MANIFEST.name == "sales"
    assert MANIFEST.route_prefix == "/sales"
    assert "sales:order:invoice" in MANIFEST.permissions
    assert "master_data.item.created" in MANIFEST.event_subscribers
    assert "master_data.partner.created" in MANIFEST.event_subscribers
