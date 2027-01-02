"""Unit tests for CRM schemas and manifest wiring."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.crm.manifest import MANIFEST
from modules.crm.schemas import ActivityCreate, LeadCreate


def test_lead_schema_normalizes_codes_and_text() -> None:
    lead = LeadCreate(
        lead_number=" lead-0042 ",
        company_name="  Northwind Traders ",
        contact_name="  Maya Patel ",
        expected_value=Decimal("4500.00"),
        currency=" usd ",
        partner_code=" cust-9 ",
    )
    assert lead.lead_number == "LEAD-0042"
    assert lead.company_name == "Northwind Traders"
    assert lead.contact_name == "Maya Patel"
    assert lead.currency == "USD"
    assert lead.partner_code == "CUST-9"


def test_lead_and_activity_validation_rejects_bad_input() -> None:
    with pytest.raises(ValidationError):
        LeadCreate(
            lead_number="LEAD-1",
            company_name="Bad Co",
            contact_name="Bob",
            expected_value=Decimal("-10.00"),
        )
    with pytest.raises(ValidationError):
        ActivityCreate(activity_type="call", summary="   ")


def test_crm_manifest_and_full_suite_subscribers_bind_strictly() -> None:
    assert MANIFEST.name == "crm"
    assert MANIFEST.route_prefix == "/crm"
    assert "crm:activity:write" in MANIFEST.permissions
    assert "master_data.partner.created" in MANIFEST.event_subscribers
    assert "sales.order.invoiced" in MANIFEST.event_subscribers

    registry = ModuleRegistry()
    registry.discover_and_load(["master_data", "accounting", "sales", "crm"])
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 18
    subs = bus.subscriber_map()
    assert len(subs["master_data.partner.created"]) == 3
    assert len(subs["sales.order.invoiced"]) == 2
