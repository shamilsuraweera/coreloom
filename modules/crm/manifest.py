"""Plugin manifest for the crm module."""

from core.kernel import ModuleManifest
from modules.crm.api import register_routes
from modules.crm.ui import register_ui

MANIFEST = ModuleManifest(
    name="crm",
    label="CRM",
    icon="support_agent",
    route_prefix="/crm",
    description="Lead pipeline, MongoDB activity timelines, and synced sales revenue.",
    permissions=(
        "crm:lead:read",
        "crm:lead:write",
        "crm:activity:write",
    ),
    event_subscribers={
        "master_data.partner.created": "modules.crm.events.handle_partner_created",
        "sales.order.invoiced": "modules.crm.events.handle_sales_order_invoiced",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.crm.models_pg",
    mongo_documents_module="modules.crm.models_mongo",
)
