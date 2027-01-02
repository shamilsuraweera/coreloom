"""Plugin manifest for the accounting module."""

from core.kernel import ModuleManifest
from modules.accounting.api import register_routes
from modules.accounting.ui import register_ui

MANIFEST = ModuleManifest(
    name="accounting",
    label="Accounting",
    icon="account_balance",
    route_prefix="/accounting",
    description="Chart of accounts, journal entries, and double-entry ledger.",
    permissions=(
        "accounting:account:read",
        "accounting:account:write",
        "accounting:journal:read",
        "accounting:journal:post",
    ),
    event_subscribers={
        "master_data.item.created": "modules.accounting.events.handle_item_created",
        "master_data.partner.created": "modules.accounting.events.handle_partner_created",
        "sales.order.invoiced": "modules.accounting.events.handle_sales_order_invoiced",
        "sales.order.paid": "modules.accounting.events.handle_sales_order_paid",
        "expenses.expense.approved": "modules.accounting.events.handle_expense_approved",
        "expenses.expense.paid": "modules.accounting.events.handle_expense_paid",
        "purchasing.order.billed": "modules.accounting.events.handle_purchase_order_billed",
        "purchasing.order.paid": "modules.accounting.events.handle_purchase_order_paid",
        "credit_bills.bill.issued": "modules.accounting.events.handle_credit_bill_issued",
        "credit_bills.bill.refunded": "modules.accounting.events.handle_credit_bill_refunded",
        "vendor_bills.bill.posted": "modules.accounting.events.handle_vendor_bill_posted",
        "vendor_bills.bill.paid": "modules.accounting.events.handle_vendor_bill_paid",
        "customer_invoices.invoice.posted": (
            "modules.accounting.events.handle_customer_invoice_posted"
        ),
        "customer_invoices.invoice.paid": "modules.accounting.events.handle_customer_invoice_paid",
        "banking.adjustment.posted": "modules.accounting.events.handle_bank_adjustment_posted",
    },
    register_routes=register_routes,
    register_ui=register_ui,
    pg_models_module="modules.accounting.models_pg",
    mongo_documents_module="modules.accounting.models_mongo",
)
