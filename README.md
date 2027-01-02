# Coreloom

**Coreloom** is a 100% Python unified business application suite built as a **modular monolith** (Core Kernel + pluggable domain modules).

It includes foundational core services and nine connected business modules (`master_data`, `accounting`, `sales`, `purchasing`, `vendor_bills`, `credit_bills`, `crm`, `inventory`, and `expenses`), and is designed to grow over time into a broad suite of business applications—all running inside a single, cohesive, config-driven platform.

---

## Architecture Highlights

- **Modular Monolith (`core/` + `modules/`):**
  - `core/` provides the dynamic module registry (`kernel.py`), authentication (`auth.py`), RBAC (`Module -> Resource -> Action` in `rbac.py`), shared FastAPI auth/RBAC dependencies (`api_deps.py`), multi-tenant foundation (`tenant.py`), bounded MongoDB audit logging with stdlib `compression.zstd` exports (`audit.py`), internal event bus + transactional outbox worker (`events.py`), idempotent replay (`backfill.py`), and shared NiceGUI/FastAPI shell (`ui/`, `main.py`).
  - `modules/` contains self-contained pluggable business apps. Modules are enabled or disabled via `ENABLED_MODULES` in `.env` and expose a declarative `ModuleManifest`.
  - **Strict boundaries:** Modules never import another module's database models or repositories directly (enforced by an AST test in `tests/unit/test_boundaries.py`). Cross-module communication uses explicit service contracts or domain events.
- **Event-Driven Integrations (34 live subscriber bindings):**
  ```text
  master_data ──(item.created / partner.created)──► sales, purchasing, vendor_bills, inventory, crm, expenses, accounting, credit_bills
  sales ──(sales.order.invoiced)──────────────────► accounting (DR 1200 AR / CR 4000·4100 Rev), crm, inventory, credit_bills
        └──(sales.order.paid)─────────────────────► accounting (DR 1000 Cash / CR 1200 AR)
  purchasing ──(purchasing.order.received)────────► inventory (auto-receives product stock)
             ├──(purchasing.order.billed)─────────► accounting (DR 5000 Exp / CR 2000 AP), credit_bills, vendor_bills (no duplicate AP!)
             └──(purchasing.order.paid)───────────► accounting (DR 2000 AP / CR 1000 Cash), vendor_bills (marks paid)
  vendor_bills ──(vendor_bills.bill.posted)───────► accounting (DR 5000 Exp / CR 2000 AP for standalone bills)
               └──(vendor_bills.bill.paid)────────► accounting (DR 2000 AP / CR 1000 Cash for partial/full payments)
  expenses ──(expenses.expense.approved)──────────► accounting (DR 5000 Exp / CR 2000 AP), credit_bills
           └──(expenses.expense.paid)─────────────► accounting (DR 2000 AP / CR 1000 Cash)
  credit_bills ──(credit_bills.bill.issued)───────► accounting (AP/AR reversal), vendor_bills (offsets balance_due)
               └──(credit_bills.bill.refunded)────► accounting (cash refund settlement vs AP/AR)
  crm ──(crm.lead.won)────────────────────────────► master_data (auto-creates customer if unlinked) & sales (Won CRM Deals queue)
  inventory ──(inventory.stock.low)───────────────► purchasing (opens reorder alert)
            └──(inventory.stock.adjusted)─────────► purchasing (auto-resolves alert on restock)
  ```
- **Polyglot Persistence:**
  - **PostgreSQL 19** (`SQLAlchemy 2.x async` + `psycopg` + `Alembic`): Strict ACID transactional data—tenants, users, RBAC, catalog items/partners, sales/purchase orders, vendor bills & partial payments, credit bills, CRM leads, stock balances & movements, expenses, double-entry financial ledgers, and `core_outbox_events`.
  - **MongoDB 9** (`PyMongo Async` + `Beanie`): Flexible/nested records—dynamic item/partner attributes, order notes/metadata, CRM activity timelines, warehouse/bin metadata, expense/bill/credit receipt details, event-synced read projections, and bounded audit snapshots.
  - **Consistency:** Transactional Outbox Pattern in PostgreSQL with `LISTEN`/`NOTIFY` wake-ups and polling fallback. No distributed 2PC.
  - **Universal IDs:** Python 3.14 native `uuid.uuid7()` across both PostgreSQL and MongoDB.

---

## Current & Planned Business Modules

| Module | Status | Description |
| :--- | :--- | :--- |
| **Core Kernel** (`core/`) | Ready | Auth (Argon2id), RBAC, tenant model, module registry, event bus/outbox worker, `core.backfill`, audit log (`.jsonl.zst` export), NiceGUI shell |
| **Master Data** (`master_data`) | Ready | Catalog items, partners, flexible MongoDB attributes, REST API, `/master-data` UI |
| **Accounting** (`accounting`) | Ready | Chart of accounts, balanced double-entry journals, live trial balance, auto-posts across all operational modules, `/accounting` UI |
| **Sales** (`sales`) | Ready | Draft sales orders, invoicing, customer payments (`DR Cash / CR AR`), Won CRM Deals queue, `/sales` UI |
| **Purchasing** (`purchasing`) | Ready | Purchase orders (`draft` → `received` → `billed` → `paid`), low-stock reorder alerts, `/purchasing` UI |
| **Vendor Bills** (`vendor_bills`) | Ready | Unified AP ledger (standalone + PO-synced bills), due-date aging (`1-30d`/`31-60d`/`60+d`), partial/full payments, auto credit-bill offsets, `/vendor-bills` UI |
| **Credit Bills** (`credit_bills`) | Ready | Vendor credit bills (AP reduction) & customer credit notes (AR reduction), cash refund settlement, `/credit-bills` UI |
| **CRM** (`crm`) | Ready | Lead pipeline, MongoDB activity timelines, emits `crm.lead.won`, synced customers & sales revenue, `/crm` UI |
| **Inventory** (`inventory`) | Ready | ACID stock balances & movement ledger, MongoDB warehouse/bin metadata, idempotent receipt/deduction, low-stock alerts, `/inventory` UI |
| **Expenses** (`expenses`) | Ready | Expense categories, approval/payment lifecycle, MongoDB receipt details, AP accrual & cash settlement, `/expenses` UI |
| **Future Modules** | Planned | HR & Payroll, Reporting/Financial Statements (consumes `accounting.journal.posted`), Manufacturing |

---

## Quick Start (Ubuntu Linux)

### Setup

```bash
cp .env.example .env
uv sync
uv run alembic upgrade head                                                    # 0001 → 0011
uv run python -m core.seed --email admin@coreloom.local --password "change-me" # 43 RBAC permissions
uv run uvicorn core.main:app --host 127.0.0.1 --port 8080 --reload
```

- **Web UI:** http://127.0.0.1:8080/ (`/master-data`, `/purchasing`, `/vendor-bills`, `/credit-bills`, `/inventory`, `/expenses`, `/crm`, `/sales`, `/accounting`, `/admin/*`)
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
├── modules/
│   ├── master_data/       # Catalog items, partners & dynamic MongoDB attributes
│   ├── accounting/        # Chart of accounts, double-entry journals & trial balance
│   ├── sales/             # Sales orders, invoicing, customer payments & won deals
│   ├── purchasing/        # Purchase orders, goods receipt, billing, vendor payments & reorder alerts
│   ├── vendor_bills/      # Unified AP bills ledger, aging, partial payments & PO/credit sync
│   ├── credit_bills/      # Vendor credit bills, customer credit notes & AP/AR reversals
│   ├── crm/               # Lead pipeline, MongoDB activity timelines & synced sales revenue
│   ├── inventory/         # ACID stock balances, movement ledger & auto-receipts/deductions
│   └── expenses/          # Expense categories, approvals, receipts & AP/cash accounting sync
├── migrations/            # Async Alembic migrations (0001 → 0011)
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
3. Add an Alembic migration under `migrations/versions/`.
4. Add `"<module_name>"` to `ENABLED_MODULES` in `.env`, `.env.example`, and `core/config.py`.
5. Run `uv run alembic upgrade head`, `uv run python -m core.seed`, `uv run python -m core.backfill`, `uv run ruff check .`, and `uv run pytest -v`.
6. Update this `README.md`.

---

## License

See [LICENSE](LICENSE).
