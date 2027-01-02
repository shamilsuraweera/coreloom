"""Plugin manifest for the vendor_bills module."""

from core.kernel import ModuleManifest
from modules.vendor_bills.api import register_routes
from modules.vendor_bills.ui import register_ui

MANIFEST = ModuleManifest(
    name="vendor_bills",
    label="Vendor Bills",
    icon="description",
    route_prefix="/vendor-bills",
    description="Unified AP ledger, due-date aging, partial payments, and PO/credit offsets.",
    permissions=(
        "vendor_bills:bill:read",
        "vendor_bills:bill:write",
        "vendor_bills:bill:post",
        "vendor_bills:bill:pay",
    ),
    event_subscribers={
        "master_data.partner.created": "modules.vendor_bills.events.handle_partner_created",
        "purchasing.order.billed": "modules.vendor_bills.events.handle_purchase_order_billed",
        "purchasing.order.paid": "modules.vendor_bills.events.handle_purchase_order_paid",
        "credit_bills.bill.issued": "modules.vendor_bills.events.handle_credit_bill_issued",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.vendor_bills.models_pg",
    mongo_documents_module="modules.vendor_bills.models_mongo",
)
