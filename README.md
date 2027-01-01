# Coreloom

**Coreloom** is a 100% Python unified business application suite built as a **modular monolith** (Core Kernel + pluggable domain modules).

It starts with foundational core services and its first connected modules (`master_data` and `accounting`), and is designed to grow over time into a broad suite of business applications—such as **Master Data, Accounting, Inventory, Orders, CRM, HR, and more**—all running inside a single, cohesive, config-driven platform.

---

## Architecture Highlights

- **Modular Monolith (`core/` + `modules/`):**
  - `core/` provides the dynamic module registry (`kernel.py`), authentication (`auth.py`), RBAC (`Module -> Resource -> Action` in `rbac.py`), multi-tenant foundation (`tenant.py`), bounded MongoDB audit logging with stdlib `compression.zstd` exports (`audit.py`), internal event bus + transactional outbox worker (`events.py`), and shared NiceGUI/FastAPI shell (`ui/`, `main.py`).
  - `modules/` contains self-contained pluggable business apps. Modules are enabled or disabled via `ENABLED_MODULES` in `.env` and expose a declarative `ModuleManifest`.
  - **Strict boundaries:** Modules never import another module's database models or repositories directly (enforced by an AST test in `tests/unit/test_boundaries.py`). Cross-module communication uses explicit service contracts or domain events.
- **Polyglot Persistence:**
  - **PostgreSQL 19** (`SQLAlchemy 2.x async` + `psycopg` + `Alembic`): Strict ACID transactional data—tenants, users, RBAC, financial ledgers, master records, and `core_outbox_events`.
  - **MongoDB 9** (`PyMongo Async` + `Beanie`): Flexible/nested records—dynamic entity attributes, timelines, projections, and bounded audit snapshots.
  - **Consistency:** Transactional Outbox Pattern in PostgreSQL with `LISTEN`/`NOTIFY` wake-ups and polling fallback. No distributed 2PC.
  - **Universal IDs:** Python 3.14 native `uuid.uuid7()` across both PostgreSQL and MongoDB.
- **100% Python Stack:**
  - Python `3.14` managed strictly via `uv` (`.venv` + `uv.lock`)
  - NiceGUI + FastAPI reactive business UI
  - `ruff` (lint + format) & `pytest` (unit + integration)

---

## Planned & Current Business Modules

| Module | Status | Description |
| :--- | :--- | :--- |
| **Core Kernel** (`core/`) | Ready (Phase 2) | Auth (Argon2id), RBAC, tenant model, module registry, event bus/outbox worker, audit log (`.jsonl.zst` export), NiceGUI shell |
| **Master Data** (`master_data`) | Scaffolded (Phase 3 next) | Catalog items, partners, and flexible MongoDB attributes |
| **Accounting** (`accounting`) | Scaffolded (Phase 3 next) | Chart of accounts, journal entries, and double-entry ledger synced via events |
| **Future Modules** | Planned | Inventory, Sales/Orders, Purchasing, CRM, HR & Payroll, Reporting, and additional business apps as pluggable modules |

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

# 3. Run database migrations
uv run alembic upgrade head

# 4. Seed default tenant, RBAC permissions/roles, and bootstrap admin user
uv run python -m core.seed --email admin@coreloom.local --password "your-strong-password"
```

### Run the App

```bash
uv run uvicorn core.main:app --host 127.0.0.1 --port 8080 --reload
```

- **Web UI:** http://127.0.0.1:8080/ (redirects to `/login`)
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
```

---

## Project Layout

```text
coreloom/
├── core/                  # Shared kernel, auth, RBAC, tenant, audit, events, DB pools, UI shell
├── modules/               # Pluggable business apps (each a self-contained vertical slice)
│   ├── master_data/       # Catalog items, partners & dynamic MongoDB attributes
│   └── accounting/        # Chart of accounts, journals & ledger projections
├── migrations/            # Async Alembic migrations
├── tests/
│   ├── unit/              # Boundary checks, kernel, RBAC, auth, audit zstd, event bus
│   └── integration/       # Live PostgreSQL 19, MongoDB 9, and outbox worker tests
├── alembic.ini
├── pyproject.toml         # uv deps, ruff & pytest config
├── uv.lock
└── .env.example
```

---

## Roadmap

- [x] **Phase 1:** Workspace isolation (`uv` + Python 3.14), DB pools, Alembic migrations, boundary tests
- [x] **Phase 2:** Core kernel, auth, RBAC, dynamic module registry, NiceGUI shell, MongoDB audit log (`compression.zstd`), event bus + `LISTEN`/`NOTIFY` outbox relay worker
- [ ] **Phase 3:** First two connected business modules (`master_data` + `accounting`) communicating strictly via service contracts & domain events
- [ ] **Future Phases:** Expand the module ecosystem into a full suite of integrated business applications (Inventory, Orders, CRM, HR, Analytics, etc.)

---

## License

See [LICENSE](LICENSE).
