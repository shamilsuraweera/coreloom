"""Plugin manifest for the customer_invoices module."""

from core.kernel import ModuleManifest
from modules.customer_invoices.api import register_routes
from modules.customer_invoices.ui import register_ui

MANIFEST = ModuleManifest(
    name="customer_invoices",
    label="Customer Invoices",
    icon="receipt_long",
    route_prefix="/customer-invoices",
    description="Unified AR ledger, due-date aging, partial receipts, and SO/credit offsets.",
    permissions=(
        "customer_invoices:invoice:read",
        "customer_invoices:invoice:write",
        "customer_invoices:invoice:post",
        "customer_invoices:invoice:pay",
    ),
    event_subscribers={
        "master_data.partner.created": "modules.customer_invoices.events.handle_partner_created",
        "sales.order.invoiced": "modules.customer_invoices.events.handle_sales_order_invoiced",
        "sales.order.paid": "modules.customer_invoices.events.handle_sales_order_paid",
        "credit_bills.bill.issued": "modules.customer_invoices.events.handle_credit_bill_issued",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.customer_invoices.models_pg",
    mongo_documents_module="modules.customer_invoices.models_mongo",
)
