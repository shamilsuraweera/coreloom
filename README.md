# Coreloom

**Coreloom** is a 100% Python unified business application suite built as a **modular monolith** (Core Kernel + pluggable domain modules).

It includes foundational core services and eight connected business modules (`master_data`, `accounting`, `sales`, `purchasing`, `crm`, `inventory`, `expenses`, and `credit_bills`), and is designed to grow over time into a broad suite of business applications—such as **Master Data, Accounting, Sales, Purchasing, Credit Bills, CRM, Inventory, Expenses, HR & Payroll, Reporting, and more**—all running inside a single, cohesive, config-driven platform.

---

## Architecture Highlights

- **Modular Monolith (`core/` + `modules/`):**
  - `core/` provides the dynamic module registry (`kernel.py`), authentication (`auth.py`), RBAC (`Module -> Resource -> Action` in `rbac.py`), shared FastAPI auth/RBAC dependencies (`api_deps.py`), multi-tenant foundation (`tenant.py`), bounded MongoDB audit logging with stdlib `compression.zstd` exports (`audit.py`), internal event bus + transactional outbox worker (`events.py`), and shared NiceGUI/FastAPI shell (`ui/`, `main.py`).
  - `modules/` contains self-contained pluggable business apps. Modules are enabled or disabled via `ENABLED_MODULES` in `.env` and expose a declarative `ModuleManifest`.
  - **Strict boundaries:** Modules never import another module's database models or repositories directly (enforced by an AST test in `tests/unit/test_boundaries.py`). Cross-module communication uses explicit service contracts or domain events.
- **Event-Driven Integrations:**
  ```text
  master_data ──(item.created / partner.created)──► sales, purchasing, inventory, crm, expenses, accounting, credit_bills
  sales ──(sales.order.invoiced)──────────────────► accounting (DR 1200 AR / CR 4000·4100 Rev), crm, inventory, credit_bills
        └──(sales.order.paid)─────────────────────► accounting (DR 1000 Cash / CR 1200 AR)
  purchasing ──(purchasing.order.received)────────► inventory (auto-receives product stock)
             ├──(purchasing.order.billed)─────────► accounting (DR 5000 Exp / CR 2000 AP), credit_bills
             └──(purchasing.order.paid)───────────► accounting (DR 2000 AP / CR 1000 Cash)
  expenses ──(expenses.expense.approved)──────────► accounting (DR 5000 Exp / CR 2000 AP), credit_bills
           └──(expenses.expense.paid)─────────────► accounting (DR 2000 AP / CR 1000 Cash)
  credit_bills ──(credit_bills.bill.issued)───────► accounting (vendor: DR 2000 AP / CR 5000 Exp; customer: DR 4000 Rev / CR 1200 AR)
               └──(credit_bills.bill.refunded)────► accounting (cash refund settlement vs AP/AR)
  crm ──(crm.lead.won)────────────────────────────► master_data (auto-creates customer if unlinked) & sales (Won CRM Deals queue)
  inventory ──(inventory.stock.low)───────────────► purchasing (opens reorder alert)
            └──(inventory.stock.adjusted)─────────► purchasing (auto-resolves alert on restock)
  ```
- **Polyglot Persistence:**
  - **PostgreSQL 19** (`SQLAlchemy 2.x async` + `psycopg` + `Alembic`): Strict ACID transactional data—tenants, users, RBAC, catalog items/partners, sales/purchase orders, CRM leads, stock balances & movements, expenses, credit bills, double-entry financial ledgers, and `core_outbox_events`.
  - **MongoDB 9** (`PyMongo Async` + `Beanie`): Flexible/nested records—dynamic item/partner attributes, order notes/metadata, CRM activity timelines, warehouse/bin metadata, expense/credit receipt details, event-synced read projections, and bounded audit snapshots.
  - **Consistency:** Transactional Outbox Pattern in PostgreSQL with `LISTEN`/`NOTIFY` wake-ups and polling fallback. No distributed 2PC.
  - **Universal IDs:** Python 3.14 native `uuid.uuid7()` across both PostgreSQL and MongoDB.
- **100% Python Stack:**
  - Python `3.14` managed strictly via `uv` (`.venv` + `uv.lock`)
  - NiceGUI + FastAPI reactive business UI
  - `ruff` (lint + format) & `pytest` (unit + integration)

---

## Current & Planned Business Modules

| Module | Status | Description |
| :--- | :--- | :--- |
| **Core Kernel** (`core/`) | Ready | Auth (Argon2id), RBAC, tenant model, module registry, event bus/outbox worker, audit log (`.jsonl.zst` export), NiceGUI shell |
| **Master Data** (`master_data`) | Ready | Catalog items, partners, flexible MongoDB attributes, REST API, `/master-data` UI, emits `item.created` & `partner.created` events |
| **Accounting** (`accounting`) | Ready | Chart of accounts, balanced double-entry journals, live trial balance, MongoDB projections, auto-posts sales, PO bill, expense & credit bill journals, `/accounting` UI |
| **Sales** (`sales`) | Ready | Draft sales orders from synced `master_data` projections, MongoDB order details, one-click invoicing emitting `sales.order.invoiced`, `/sales` UI |
| **Purchasing** (`purchasing`) | Ready | Purchase orders (`draft` → `received` → `billed`), auto-receives product stock into Inventory, auto-posts vendor bills (AP) in Accounting, `/purchasing` UI |
| **Credit Bills** (`credit_bills`) | Ready | Vendor credit bills (AP reduction) & customer credit notes (AR reduction), synced source docs (SO/PO/Expense), cash refund settlement, `/credit-bills` UI |
| **CRM** (`crm`) | Ready | Lead pipeline (`new` → `qualified` → `proposal` → `won`/`lost`), MongoDB activity timelines, emits `crm.lead.won`, syncs `master_data` customers & `sales` revenue, `/crm` UI |
| **Inventory** (`inventory`) | Ready | ACID stock balances & movement ledger, MongoDB warehouse/bin metadata, auto-tracks `product` items, idempotent receipt/deduction from Purchasing & Sales, low-stock alerts, `/inventory` UI |
| **Expenses** (`expenses`) | Ready | Expense categories mapped to GL accounts, `draft` → `submitted` → `approved`/`rejected` → `paid` workflow, MongoDB receipt details & itemized splits, synced vendors, auto-posts AP accrual & cash settlement journals in Accounting, `/expenses` UI |
| **Future Modules** | Planned | HR & Payroll, Reporting/Analytics, Manufacturing, and additional business apps as pluggable modules |

---

## Quick Start (Ubuntu Linux)

### Prerequisites
- Python `3.14`
- PostgreSQL `19` (default `localhost:5432`)
- MongoDB `9` (default `localhost:27017`)
- [`uv`](https://docs.astral.sh/uv/) (standalone install; never modifies `/usr/bin/python3`)

### Setup

```bash
# 1. Configure environment variables
cp .env.example .env
# Edit .env with your PostgreSQL/MongoDB credentials and SECRET_KEY

# 2. Install locked dependencies into .venv
uv sync

# 3. Run database migrations (0001 → 0010)
uv run alembic upgrade head

# 4. Seed default tenant, RBAC permissions/roles (39 permissions), and bootstrap admin user
uv run python -m core.seed --email admin@coreloom.local --password "your-strong-password"
```

### Run the App

```bash
uv run uvicorn core.main:app --host 127.0.0.1 --port 8080 --reload
```

- **Web UI:** http://127.0.0.1:8080/ (redirects to `/login`)
  - `/master-data` — Catalog items & partners
  - `/purchasing` — Purchase orders, goods receipt & vendor billing
  - `/credit-bills` — Vendor credit bills, customer credit notes & refunds
  - `/inventory` — Stock balances, receipts, adjustments & movement ledger
  - `/expenses` — Expenses, approvals, categories, spend breakdown & synced vendors
  - `/crm` — Leads, pipeline stages, activity timelines & synced revenue
  - `/sales` — Sales orders, invoicing & synced catalog
  - `/accounting` — Chart of accounts, journal entries, trial balance & synced projections
  - `/admin/modules`, `/admin/events`, `/admin/audit` — Platform administration & `.jsonl.zst` audit export
- **Health endpoint:** http://127.0.0.1:8080/health

### Quality Checks & Tests

```bash
# Lint & format checks
uv run ruff check .
uv run ruff format --check .

# Unit tests (no databases required; includes module boundary AST check)
uv run pytest -m "not integration"

# Integration tests (requires live PostgreSQL 19 & MongoDB 9)
uv run pytest -m integration -v

# Full test suite (unit + integration)
uv run pytest -v
```

---

## Project Layout

```text
coreloom/
├── core/                  # Shared kernel, auth, RBAC, API deps, tenant, audit, events, DB pools, UI shell
├── modules/               # Pluggable business apps (each a self-contained vertical slice)
│   ├── master_data/       # Catalog items, partners & dynamic MongoDB attributes
│   ├── accounting/        # Chart of accounts, double-entry journals, trial balance & projections
│   ├── sales/             # Sales orders, invoicing & Order-to-Cash integration
│   ├── purchasing/        # Purchase orders, goods receipt & Procure-to-Pay integration
│   ├── credit_bills/      # Vendor credit bills, customer credit notes & AP/AR reversals
│   ├── crm/               # Lead pipeline, MongoDB activity timelines & synced sales revenue
│   ├── inventory/         # ACID stock balances, movement ledger & auto-receipts/deductions
│   └── expenses/          # Expense categories, approvals, receipts & AP/cash accounting sync
├── migrations/            # Async Alembic migrations (0001 → 0010)
├── tests/
│   ├── unit/              # Boundary AST checks, kernel, RBAC, auth, audit zstd, event bus, schemas
│   └── integration/       # Live PostgreSQL 19, MongoDB 9, outbox worker & full cross-module E2E tests
├── alembic.ini
├── pyproject.toml         # uv deps, ruff & pytest config
├── uv.lock
└── .env.example
```

---

## Adding a New Module

1. Create a vertical slice under `modules/<module_name>/` (`manifest.py`, `schemas.py`, `models_pg.py`, `models_mongo.py`, `repositories.py`, `services.py`, `events.py`, `api.py`, `ui.py`).
2. Communicate with other modules strictly via `core/events.py` (outbox domain events) or explicit public service contracts—never import another module's `models_pg`, `models_mongo`, or `repositories`.
3. Add an Alembic migration under `migrations/versions/`.
4. Add `"<module_name>"` to `ENABLED_MODULES` in `.env` (and `.env.example` / `core/config.py`).
5. Run `uv run alembic upgrade head`, `uv run python -m core.seed` (to sync new RBAC permissions), `uv run python -m core.backfill` (to replay past outbox events into the new module's projections idempotently), `uv run ruff check .`, and `uv run pytest -v`.
6. Update the modules table, layout, and roadmap in this `README.md`.

---

## Roadmap

- [x] **Phase 1:** Workspace isolation (`uv` + Python 3.14), DB pools, Alembic migrations, boundary tests
- [x] **Phase 2:** Core kernel, auth, RBAC, dynamic module registry, NiceGUI shell, MongoDB audit log (`compression.zstd`), event bus + `LISTEN`/`NOTIFY` outbox relay worker
- [x] **Phase 3:** First two connected business modules (`master_data` + `accounting`) communicating strictly via domain events
- [x] **Sales Module:** Order-to-Cash integration (`master_data` → `sales` → `accounting` auto-posted AR/Revenue journals)
- [x] **CRM Module:** Lead pipeline, MongoDB activity timelines, `crm.lead.won` outbox event, synced `master_data` customers & `sales` revenue
- [x] **Inventory Module:** ACID stock balances, movement ledger, MongoDB warehouse/bin metadata, idempotent stock receipts/deductions, low-stock outbox alerts
- [x] **Expenses Module:** Expense categories, approval/payment lifecycle, MongoDB receipt details, synced vendors, auto-posted AP accrual & cash settlement journals in Accounting
- [x] **Purchasing Module:** Procure-to-Pay (`master_data` → `purchasing` → `inventory` auto-receipt & `accounting` auto-posted vendor bills)
- [x] **Credit Bills Module:** Vendor credit bills & customer credit notes reversing AP/AR with cash refund settlement
- [ ] **Future Phases:** Expand the module ecosystem into a full suite of integrated business applications (HR & Payroll, Reporting/Analytics, etc.)

---

## License

See [LICENSE](LICENSE).
