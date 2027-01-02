"""Plugin manifest for the sales module."""

from core.kernel import ModuleManifest
from modules.sales.api import register_routes
from modules.sales.ui import register_ui

MANIFEST = ModuleManifest(
    name="sales",
    label="Sales",
    icon="shopping_cart",
    route_prefix="/sales",
    description="Sales orders, invoicing, and Order-to-Cash integration.",
    permissions=(
        "sales:order:read",
        "sales:order:write",
        "sales:order:invoice",
        "sales:order:pay",
    ),
    event_subscribers={
        "master_data.item.created": "modules.sales.events.handle_item_created",
        "master_data.partner.created": "modules.sales.events.handle_partner_created",
        "crm.lead.won": "modules.sales.events.handle_crm_lead_won",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.sales.models_pg",
    mongo_documents_module="modules.sales.models_mongo",
)
