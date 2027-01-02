# Coreloom

**Coreloom** is a 100% Python unified business application suite built as a **modular monolith** (Core Kernel + pluggable domain modules).

It includes foundational core services and **12 connected business modules** (`master_data`, `accounting`, `sales`, `customer_invoices`, `purchasing`, `vendor_bills`, `credit_bills`, `banking`, `crm`, `inventory`, `expenses`, and `reporting`), with **100% of domain events wired** (**43 live subscriber bindings**), and is designed to keep growing into a broad ERP suite—all running inside a single, cohesive, config-driven platform.

---

## Architecture Highlights

- **Modular Monolith (`core/` + `modules/`):**
  - `core/` provides the dynamic module registry (`kernel.py`), authentication (`auth.py`), RBAC (`Module -> Resource -> Action` in `rbac.py`), shared FastAPI auth/RBAC dependencies (`api_deps.py`), multi-tenant foundation (`tenant.py`), bounded MongoDB audit logging with stdlib `compression.zstd` exports (`audit.py`), internal event bus + transactional outbox worker (`events.py`), idempotent replay (`backfill.py`), and shared NiceGUI/FastAPI shell (`ui/`, `main.py`).
  - `modules/` contains self-contained pluggable business apps enabled via `ENABLED_MODULES` in `.env` and exposing a declarative `ModuleManifest`.
  - **Strict boundaries:** Modules never import another module's database models or repositories directly (enforced by an AST test in `tests/unit/test_boundaries.py`).
- **Event-Driven Integrations (100% of emitted events subscribed — 43 bindings):**
  ```text
  master_data ──(item.created / partner.created)──► sales, customer_invoices, purchasing, vendor_bills, inventory, crm, expenses, accounting, credit_bills
  sales ──(sales.order.invoiced)──────────────────► accounting (DR 1200 AR / CR 4000·4100 Rev), crm, inventory, credit_bills, customer_invoices
        └──(sales.order.paid)─────────────────────► accounting (DR 1000 Cash / CR 1200 AR), customer_invoices
  customer_invoices ──(customer_invoices.invoice.posted)► accounting (DR 1200 AR / CR 4000·4100 Rev for standalone invoices)
                    └──(customer_invoices.invoice.paid)──► accounting (DR 1000 Cash / CR 1200 AR for partial/full receipts)
  purchasing ──(purchasing.order.received)────────► inventory (auto-receives product stock)
             ├──(purchasing.order.billed)─────────► accounting (DR 5000 Exp / CR 2000 AP), credit_bills, vendor_bills
             └──(purchasing.order.paid)───────────► accounting (DR 2000 AP / CR 1000 Cash), vendor_bills
  vendor_bills ──(vendor_bills.bill.posted)───────► accounting (DR 5000 Exp / CR 2000 AP for standalone bills)
               └──(vendor_bills.bill.paid)────────► accounting (DR 2000 AP / CR 1000 Cash for partial/full payments)
  expenses ──(expenses.expense.approved)──────────► accounting (DR 5000 Exp / CR 2000 AP), credit_bills
           └──(expenses.expense.paid)─────────────► accounting (DR 2000 AP / CR 1000 Cash)
  credit_bills ──(credit_bills.bill.issued)───────► accounting (AP/AR reversal), vendor_bills & customer_invoices (offsets balance_due)
               └──(credit_bills.bill.refunded)────► accounting (cash refund settlement vs AP/AR)
  banking ──(banking.adjustment.posted)───────────► accounting (DR/CR 1000 Cash vs fee 5000 / interest 4100)
  crm ──(crm.lead.won)────────────────────────────► master_data (auto-creates customer if unlinked) & sales (Won CRM Deals queue)
  inventory ──(inventory.stock.low)───────────────► purchasing (opens reorder alert)
            └──(inventory.stock.adjusted)─────────► purchasing (auto-resolves alert on restock)
  accounting ──(accounting.journal.posted)────────► reporting (CQRS P&L, Balance Sheet & Cash Flow) & banking (cash ledger movements)
  ```
- **Polyglot Persistence:**
  - **PostgreSQL 19** (`SQLAlchemy 2.x async` + `psycopg` + `Alembic`): Strict ACID transactional data across `core` + transactional modules and `core_outbox_events`.
  - **MongoDB 9** (`PyMongo Async` + `Beanie`): Flexible records, dynamic attributes, CRM timelines, receipt/bill metadata, CQRS read models (`reporting`), and bounded audit snapshots.
  - **Universal IDs & Compression:** Python 3.14 native `uuid.uuid7()` and stdlib `compression.zstd`.

---

## Current & Planned Business Modules

| Module | Status | Description |
| :--- | :--- | :--- |
| **Core Kernel** (`core/`) | Ready | Auth (Argon2id), RBAC, tenant model, module registry, event bus/outbox worker, `core.backfill`, audit log (`.jsonl.zst`), NiceGUI shell |
| **Master Data** (`master_data`) | Ready | Catalog items, partners & dynamic MongoDB attributes (`/master-data`) |
| **Accounting** (`accounting`) | Ready | Chart of accounts, double-entry journals & live trial balance (`/accounting`) |
| **Reporting** (`reporting`) | Ready | Pure CQRS P&L, Balance Sheet (`A = L + E` verified), Cash Flow, CSV & `.jsonl.zst` exports (`/reporting`) |
| **Sales** (`sales`) | Ready | Orders, invoicing, customer payments (`DR Cash / CR AR`), Won CRM Deals queue (`/sales`) |
| **Customer Invoices** (`customer_invoices`) | Ready | Unified AR ledger (standalone + SO-synced), aging (`1-30d`/`31-60d`/`60+d`), partial receipts, credit offsets (`/customer-invoices`) |
| **Purchasing** (`purchasing`) | Ready | Purchase orders (`draft` → `received` → `billed` → `paid`), low-stock reorder alerts (`/purchasing`) |
| **Vendor Bills** (`vendor_bills`) | Ready | Unified AP ledger (standalone + PO-synced), aging (`1-30d`/`31-60d`/`60+d`), partial payments, credit offsets (`/vendor-bills`) |
| **Credit Bills** (`credit_bills`) | Ready | Vendor credit bills & customer credit notes reversing AP/AR + cash refunds (`/credit-bills`) |
| **Banking** (`banking`) | Ready | Bank accounts, idempotent CSV statement import, auto-matching, fee/interest adjustments & reconciliation snapshots (`/banking`) |
| **CRM** (`crm`) | Ready | Lead pipeline, MongoDB activity timelines, emits `crm.lead.won`, synced revenue (`/crm`) |
| **Inventory** (`inventory`) | Ready | ACID stock balances & movement ledger, MongoDB warehouse/bin metadata, low-stock alerts (`/inventory`) |
| **Expenses** (`expenses`) | Ready | Expense categories, approval/payment workflow, MongoDB receipt details (`/expenses`) |
| **Future Modules** | Planned | HR & Payroll, Manufacturing/BOM |

---

## Quick Start (Ubuntu Linux)

```bash
cp .env.example .env
uv sync
uv run alembic upgrade head                                                    # 0001 → 0013
uv run python -m core.seed --email admin@coreloom.local --password "change-me" # 53 RBAC permissions
uv run uvicorn core.main:app --host 127.0.0.1 --port 8080 --reload
```

- **Web UI:** http://127.0.0.1:8080/ (`/master-data`, `/purchasing`, `/vendor-bills`, `/credit-bills`, `/banking`, `/inventory`, `/expenses`, `/crm`, `/sales`, `/customer-invoices`, `/accounting`, `/reporting`, `/admin/*`)
- **Health endpoint:** http://127.0.0.1:8080/health

### Quality Checks, Backfill & Tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run python -m core.backfill --dry-run
uv run pytest -v
```

---

## Project Layout

```text
coreloom/
├── core/                  # Kernel, auth, RBAC, API deps, tenant, audit, events, backfill, DB pools, UI shell
├── modules/               # 12 self-contained pluggable business modules
│   ├── master_data/       # Catalog items, partners & dynamic MongoDB attributes
│   ├── accounting/        # Chart of accounts, double-entry journals & trial balance
│   ├── reporting/         # CQRS P&L, Balance Sheet, Cash Flow & CSV/Zstd exports
│   ├── sales/             # Sales orders, invoicing, customer payments & won deals
│   ├── customer_invoices/ # Unified AR invoices ledger, aging, partial receipts & SO/credit sync
│   ├── purchasing/        # Purchase orders, goods receipt, billing, vendor payments & reorder alerts
│   ├── vendor_bills/      # Unified AP bills ledger, aging, partial payments & PO/credit sync
│   ├── credit_bills/      # Vendor credit bills, customer credit notes & AP/AR reversals
│   ├── banking/           # Bank accounts, CSV statements, auto-matching & reconciliation
│   ├── crm/               # Lead pipeline, MongoDB activity timelines & synced sales revenue
│   ├── inventory/         # ACID stock balances, movement ledger & auto-receipts/deductions
│   └── expenses/          # Expense categories, approvals, receipts & AP/cash accounting sync
├── migrations/            # Async Alembic migrations (0001 → 0013)
├── tests/                 # Unit (AST boundary + schemas) & live PostgreSQL/MongoDB E2E tests
├── alembic.ini
├── pyproject.toml
├── uv.lock
└── .env.example
```

---

## Adding a New Module

1. Create a vertical slice under `modules/<module_name>/` (`manifest.py`, `schemas.py`, `models_pg.py`, `models_mongo.py`, `repositories.py`, `services.py`, `events.py`, `api.py`, `ui.py`).
2. Communicate strictly via `core/events.py` (outbox domain events) or explicit public service contracts—never import another module's `models_pg`, `models_mongo`, or `repositories`.
3. Add an Alembic migration under `migrations/versions/` (if the module owns PostgreSQL tables).
4. Add `"<module_name>"` to `ENABLED_MODULES` in `.env`, `.env.example`, and `core/config.py`.
5. Run `uv run alembic upgrade head`, `uv run python -m core.seed`, `uv run python -m core.backfill`, `uv run ruff check .`, and `uv run pytest -v`.
6. Update this `README.md`.

---

## License

See [LICENSE](LICENSE).
