"""Plugin manifest for the purchasing module."""

from core.kernel import ModuleManifest
from modules.purchasing.api import register_routes
from modules.purchasing.ui import register_ui

MANIFEST = ModuleManifest(
    name="purchasing",
    label="Purchasing",
    icon="shopping_bag",
    route_prefix="/purchasing",
    description="Purchase orders, goods receipt into inventory, and AP billing.",
    permissions=(
        "purchasing:order:read",
        "purchasing:order:write",
        "purchasing:order:receive",
        "purchasing:order:bill",
        "purchasing:order:pay",
    ),
    event_subscribers={
        "master_data.item.created": "modules.purchasing.events.handle_item_created",
        "master_data.partner.created": "modules.purchasing.events.handle_partner_created",
        "inventory.stock.low": "modules.purchasing.events.handle_stock_low",
        "inventory.stock.adjusted": "modules.purchasing.events.handle_stock_adjusted",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.purchasing.models_pg",
    mongo_documents_module="modules.purchasing.models_mongo",
)
