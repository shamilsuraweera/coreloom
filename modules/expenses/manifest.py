"""Plugin manifest for the expenses module."""

from core.kernel import ModuleManifest
from modules.expenses.api import register_routes
from modules.expenses.ui import register_ui

MANIFEST = ModuleManifest(
    name="expenses",
    label="Expenses",
    icon="request_quote",
    route_prefix="/expenses",
    description="Expense categories, approvals, receipts, and AP/cash accounting sync.",
    permissions=(
        "expenses:expense:read",
        "expenses:expense:write",
        "expenses:expense:approve",
        "expenses:expense:pay",
        "expenses:category:write",
    ),
    event_subscribers={
        "master_data.partner.created": "modules.expenses.events.handle_partner_created",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.expenses.models_pg",
    mongo_documents_module="modules.expenses.models_mongo",
)
