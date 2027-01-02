"""Plugin manifest for the master_data module."""

from core.kernel import ModuleManifest
from modules.master_data.api import register_routes
from modules.master_data.ui import register_ui

MANIFEST = ModuleManifest(
    name="master_data",
    label="Master Data",
    icon="inventory_2",
    route_prefix="/master-data",
    description="Catalog items, partners, and dynamic MongoDB attributes.",
    permissions=(
        "master_data:item:read",
        "master_data:item:write",
        "master_data:partner:read",
        "master_data:partner:write",
    ),
    event_subscribers={
        "crm.lead.won": "modules.master_data.events.handle_crm_lead_won",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.master_data.models_pg",
    mongo_documents_module="modules.master_data.models_mongo",
)
