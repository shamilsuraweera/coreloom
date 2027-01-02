"""Plugin manifest for the inventory module."""

from core.kernel import ModuleManifest
from modules.inventory.api import register_routes
from modules.inventory.ui import register_ui

MANIFEST = ModuleManifest(
    name="inventory",
    label="Inventory",
    icon="warehouse",
    route_prefix="/inventory",
    description="ACID stock balances, movement ledger, and auto-deductions from sales.",
    permissions=(
        "inventory:stock:read",
        "inventory:stock:write",
    ),
    event_subscribers={
        "master_data.item.created": "modules.inventory.events.handle_item_created",
        "sales.order.invoiced": "modules.inventory.events.handle_sales_order_invoiced",
        "purchasing.order.received": "modules.inventory.events.handle_purchase_order_received",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.inventory.models_pg",
    mongo_documents_module="modules.inventory.models_mongo",
)
