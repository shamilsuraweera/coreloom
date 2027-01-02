"""Plugin manifest for the credit_bills module."""

from core.kernel import ModuleManifest
from modules.credit_bills.api import register_routes
from modules.credit_bills.ui import register_ui

MANIFEST = ModuleManifest(
    name="credit_bills",
    label="Credit Bills",
    icon="assignment_return",
    route_prefix="/credit-bills",
    description="Vendor credit bills, customer credit notes, and AP/AR reversals.",
    permissions=(
        "credit_bills:bill:read",
        "credit_bills:bill:write",
        "credit_bills:bill:issue",
        "credit_bills:bill:refund",
    ),
    event_subscribers={
        "master_data.partner.created": "modules.credit_bills.events.handle_partner_created",
        "sales.order.invoiced": "modules.credit_bills.events.handle_sales_order_invoiced",
        "purchasing.order.billed": "modules.credit_bills.events.handle_purchase_order_billed",
        "expenses.expense.approved": "modules.credit_bills.events.handle_expense_approved",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.credit_bills.models_pg",
    mongo_documents_module="modules.credit_bills.models_mongo",
)
