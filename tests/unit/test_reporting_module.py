"""Unit tests for reporting financial statement math, CSV/Zstd exports, and 10-module wiring."""

from __future__ import annotations

from decimal import Decimal

from core.events import EventBus
from core.kernel import ModuleRegistry
from modules.reporting.manifest import MANIFEST
from modules.reporting.services import (
    _build_balance_sheet_from_balances,
    _build_pnl_from_balances,
    compress_statements_zstd,
    decompress_statements_zstd,
    render_balance_sheet_csv,
    render_pnl_csv,
)


def test_pnl_balance_sheet_and_exports() -> None:
    balances = [
        {
            "account_code": "1000",
            "account_name": "Cash",
            "account_type": "asset",
            "total_debit": "500.00",
            "total_credit": "300.00",
        },
        {
            "account_code": "1200",
            "account_name": "AR",
            "account_type": "asset",
            "total_debit": "500.00",
            "total_credit": "500.00",
        },
        {
            "account_code": "2000",
            "account_name": "AP",
            "account_type": "liability",
            "total_debit": "280.00",
            "total_credit": "280.00",
        },
        {
            "account_code": "4000",
            "account_name": "Revenue",
            "account_type": "revenue",
            "total_debit": "0.00",
            "total_credit": "500.00",
        },
        {
            "account_code": "5000",
            "account_name": "Expenses",
            "account_type": "expense",
            "total_debit": "300.00",
            "total_credit": "0.00",
        },
    ]
    pnl = _build_pnl_from_balances(balances)
    assert pnl.total_revenue == Decimal("500.00")
    assert pnl.total_expenses == Decimal("300.00")
    assert pnl.net_income == Decimal("200.00")

    bs = _build_balance_sheet_from_balances(balances)
    assert bs.total_assets == Decimal("200.00")
    assert bs.total_liabilities == Decimal("0.00")
    assert bs.current_net_income == Decimal("200.00")
    assert bs.is_balanced is True

    pnl_csv = render_pnl_csv(pnl)
    assert "Net Income" in pnl_csv
    assert "200.00" in pnl_csv

    bs_csv = render_balance_sheet_csv(bs)
    assert "Total Assets" in bs_csv

    blob = compress_statements_zstd({"pnl": pnl.model_dump(mode="json")})
    decoded = decompress_statements_zstd(blob)
    assert decoded["pnl"]["net_income"] == "200.00"


def test_reporting_manifest_and_full_10_module_subscribers() -> None:
    assert MANIFEST.name == "reporting"
    assert MANIFEST.route_prefix == "/reporting"
    assert "reporting:statement:export" in MANIFEST.permissions
    assert MANIFEST.pg_models_module is None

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
        ]
    )
    bus = EventBus()
    assert registry.bind_event_subscribers(bus, strict=True) == 37
    assert "accounting.journal.posted" in bus.subscriber_map()
