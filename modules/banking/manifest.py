"""Plugin manifest for the banking module."""

from core.kernel import ModuleManifest
from modules.banking.api import register_routes
from modules.banking.ui import register_ui

MANIFEST = ModuleManifest(
    name="banking",
    label="Banking",
    icon="account_balance_wallet",
    route_prefix="/banking",
    description="Bank accounts, CSV statements, auto-matching, adjustments & reconciliation.",
    permissions=(
        "banking:account:read",
        "banking:account:write",
        "banking:statement:import",
        "banking:reconciliation:reconcile",
    ),
    event_subscribers={
        "accounting.journal.posted": "modules.banking.events.handle_journal_posted",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.banking.models_pg",
    mongo_documents_module="modules.banking.models_mongo",
)
