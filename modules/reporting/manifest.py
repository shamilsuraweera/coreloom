"""Plugin manifest for the reporting module (pure CQRS MongoDB projections)."""

from core.kernel import ModuleManifest
from modules.reporting.api import register_routes
from modules.reporting.ui import register_ui

MANIFEST = ModuleManifest(
    name="reporting",
    label="Reporting",
    icon="assessment",
    route_prefix="/reporting",
    description="Profit & Loss, Balance Sheet, Cash Flow, and CSV/Zstd exports.",
    permissions=(
        "reporting:statement:read",
        "reporting:statement:export",
    ),
    event_subscribers={
        "accounting.journal.posted": "modules.reporting.events.handle_journal_posted",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module=None,
    mongo_documents_module="modules.reporting.models_mongo",
)
