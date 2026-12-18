# Development Setup

> For contributors. Extends [Quick Start](../getting_started/quick-start.md)
> with testing, linting, type-checking, and the dev-loop ergonomics.

---

## Prerequisites

- **Python 3.11–3.13** (3.11 recommended, Python 3.14 unsupported)
  - **Intel macOS (Darwin x86_64):** use Python 3.11 or 3.12. torch Intel
    wheels end at 2.4.1 and do not cover CPython 3.13. On Apple Silicon, Python
    3.13 requires a native arm64 interpreter, not Rosetta.
- **Node.js 20.9 or newer**
- **npm, Git, Make** available on your command line

Check the installed versions.

```bash
python3.11 --version && node --version && npm --version && git --version
```

### Optional development tools

- **openssl** (for generating `SECRET_KEY`)
- **sqlite3** CLI (useful for inspecting the dev DB)
- **PostgreSQL 14+** (only if you want to test against Postgres — SQLite is the default)

---

## Setup

Install from the repository root. See the [Quick Start](../getting_started/quick-start.md)
for the complete first-run walkthrough.

```bash
git clone https://github.com/rush86999/atom.git
cd atom
PYTHON=python3.11 make setup
```

Use `PYTHON=python3.12` or `PYTHON=python3.13` if that is your installed
supported interpreter (Intel macOS and x86_64 Python under Rosetta support only
3.11 or 3.12; native Apple Silicon also supports 3.13). Setup creates
`backend/venv`, installs backend and frontend dependencies, and generates local
environment files when missing.
Keep the generated secret and encryption keys across restarts. Do not copy
someone else's environment, keys or database.

---

## Daily dev loop

Start both servers from the repository root.

```bash
make dev
```

`make dev` starts the full FastAPI backend on port **8001** and the Next.js
frontend on **3001**. Keep the terminal open and wait for **Atom is running!**
before opening the app. The launcher checks backend readiness at
http://localhost:8001/health/ready, the frontend, and the browser session
endpoint. It stops before launching if either port is already in use.

Both servers run with development reload. Backend file changes restart uvicorn,
and frontend changes hot-reload. Press **Ctrl+C** in the launch terminal to
stop both servers.

Use a matched pair of overrides to change ports.

```bash
BACKEND_PORT=8101 FRONTEND_PORT=3101 make dev
```

Open http://localhost:3101. The development launcher sets the browser API URL,
allowed origins, and hosts to match these ports.

You can also run each server in its own shell from the repository root.

```bash
# Shell 1, from the repository root
make backend
```

```bash
# Shell 2, from the repository root
make frontend
```

`make backend` runs the full `main_api_app` on port `PORT` (default 8001) with
`--reload`. `make frontend` runs the Next.js dev server on port `FE_PORT`
(default 3001) with frontend hot reload. Use the paired `make dev` launch above when changing ports.

---

## Admin password

On first boot, the bootstrap writes a random admin password to:

```
backend/logs/bootstrap_admin_password.txt   # mode 0600
```

For dev, set a known password in `backend/.env`:
```
ADMIN_PASSWORD=dev-only-not-for-production
```

Login: `POST /api/auth/login` with `{"username":"admin@example.com","password":"..."}`.

⚠️ **Never commit `.env` or the password file.** Both are in `.gitignore`.

---

## Testing

### Unit tests

```bash
# Run from repo root with PYTHONPATH set (matches launch env)
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -m pytest backend/tests/unit/ -v

# Specific module
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -m pytest backend/tests/unit/core/test_sandbox_policy.py -v

# With coverage
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -m pytest backend/tests/ \
  --cov=core --cov-report=html
```

### E2E tests

```bash
cd backend/tests/e2e_ui
./scripts/start-e2e-env.sh
pytest . -v -n 4    # 4 parallel workers
```

### Frontend tests

```bash
cd frontend-nextjs
npm test             # jest
npm run test:e2e     # playwright (requires the dev server running)
```

---

## Type checking & linting

```bash
# mypy (enforced in CI)
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -m mypy backend/core/ --config-file mypy.ini

# Frontend
cd frontend-nextjs
npm run lint
npm run type-check
```

---

## Database

### SQLite (default — zero setup)

Schema is created automatically via `Base.metadata.create_all` on first
boot. The dev DB lives at `backend/atom_dev.db`.

Inspect it:
```bash
sqlite3 backend/atom_dev.db ".tables"
sqlite3 backend/atom_dev.db "SELECT email, role FROM users;"
```

### Migrations (Alembic)

⚠️ **Run alembic from the repo root, not from `backend/`** — the local
`backend/alembic/` directory shadows the installed package.

```bash
./backend/venv/bin/alembic -c backend/alembic.ini current     # current rev
./backend/venv/bin/alembic -c backend/alembic.ini history     # all revisions
./backend/venv/bin/alembic -c backend/alembic.ini upgrade head # apply pending
./backend/venv/bin/alembic -c backend/alembic.ini downgrade -1 # rollback one
```

To create a new migration:
```bash
./backend/venv/bin/alembic -c backend/alembic.ini revision -m "description"
```

**SQLite hybrid-DB pattern**: the dev DB has schema advanced via
`Base.metadata.create_all` while alembic bookkeeping lags. New
migrations must use `op.batch_alter_table()` and guard with
`_table_exists()` / `_column_exists()`. See `CLAUDE.md` § Database
Migrations.

### PostgreSQL (optional, for production-parity testing)

```bash
createdb atom_dev
export DATABASE_URL="postgresql://user:pass@localhost:5432/atom_dev"
./backend/venv/bin/alembic -c backend/alembic.ini upgrade head
```

---

## Common dev tasks

### Add a new API route

1. Create the route file in `backend/api/your_routes.py`
2. Register it in `backend/main_api_app.py` (search for `app.include_router`) —
   that's the full app; registering in `minimal_app.py` won't expose the route
   in production.
3. Add auth via `Depends(get_current_user)` — see
   `CLAUDE.md` § Database Session Patterns
4. Write tests in `backend/tests/unit/api/test_your_routes.py`
5. Never leak `str(e)` to clients — see `CLAUDE.md` § Error Handling

### Add a new tool

1. Create `backend/tools/your_tool.py`
2. Register it in `backend/tools/registry.py`
3. If the tool touches the filesystem or network, verify it's covered
   by the [sandbox layer](../architecture/SANDBOX_LAYER.md)
4. Add tests in `backend/tests/unit/test_your_tool.py`

### Add a new LLM provider

1. Add to `PROVIDER_TIERS` and `COST_EFFICIENT_MODELS` in
   `backend/core/llm/byok_handler.py`
2. Add to `FRONTIER_MODELS` and `_FRONTIER_BY_PROVIDER` in
   `backend/core/hallucination_config.py` if it's frontier-class
3. Add to `CACHE_CAPABILITIES` in `backend/core/llm/cache_aware_router.py`
4. Add pricing to `backend/data/ai_pricing_cache.json`
5. Add provider definition to `backend/data/byok_config.json`
6. Write routing tests (see `backend/tests/unit/llm/test_glm_routing.py`
   for the template — copy it for your new provider)

### Run the full test suite before a PR

```bash
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -m pytest backend/tests/unit/ -v
cd frontend-nextjs && npm test && cd ..
```

CI runs the same suite plus mypy — see `.github/workflows/`.

---

## Debugging

### Enable verbose logging

In `backend/.env`:
```
LOG_LEVEL=DEBUG
STRUCTLOG_LEVEL=DEBUG
```

Tail the structured log:
```bash
tail -f backend/logs/atom.log | jq .    # pretty-print JSON logs
```

### Drop into a debugger

Add this anywhere in backend code to drop into pdb:
```python
import pdb; pdb.set_trace()
```

The `--reload` uvicorn flag will restart and hit your breakpoint.

### Inspect the DB during a debug session

```bash
sqlite3 backend/atom_dev.db
> .tables
> SELECT * FROM agent_executions ORDER BY created_at DESC LIMIT 5;
> .quit
```

---

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md) for:
- Security guidelines (NEVER commit `.claude/`, `.env`, secrets)
- PR process
- Commit message conventions
- Code quality standards (`backend/docs/CODE_QUALITY_STANDARDS.md`)

---

**Last Updated**: June 30, 2026
