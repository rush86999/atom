# ATOM Development Setup Guide

> **Last Updated**: August 2026

## Quick Start

### Prerequisites
- **Python 3.11–3.13** (3.11 recommended, Python 3.14 unsupported)
  - **Intel macOS (Darwin x86_64):** use Python 3.11 or 3.12. torch Intel
    wheels end at 2.4.1 and do not cover CPython 3.13. On Apple Silicon, Python
    3.13 requires a native arm64 interpreter, not Rosetta.
- **Node.js 20.9 or newer**
- **npm, Git, Make** available on your command line

### Starting the Application

Run setup once from the repository root. See
[Quick Start](../getting_started/quick-start.md) for the canonical setup and
first-run flow.

```bash
PYTHON=python3.11 make setup
```

Use `PYTHON=python3.12` or `PYTHON=python3.13` if that is your installed
supported interpreter (Intel macOS and x86_64 Python under Rosetta support only
3.11 or 3.12; native Apple Silicon also supports 3.13). Setup creates
`backend/venv`, installs backend and frontend dependencies, and generates local
environment files when missing.

#### Option 1: Makefile (Recommended)

Run this command from the repository root.

```bash
make dev         # backend :8001 + frontend :3001 together
```

Wait for **Atom is running!** before opening http://localhost:3001. The
launcher checks backend readiness at http://localhost:8001/health/ready, the
frontend, and the browser session endpoint. Both servers run with development
reload. Press **Ctrl+C** in the launch terminal to stop both servers.

To run the servers separately, use two shells from the repository root.

```bash
# Shell 1
make backend
# Shell 2
make frontend
```

## Accessing the Application

Once both services are running:

| Service | URL | Description |
|---------|-----|-------------|
| **Frontend** | http://localhost:3001 | Main application UI |
| **Backend API** | http://localhost:8001 | Full local API |
| **API Docs** | http://localhost:8001/docs | Interactive API documentation (Swagger UI) |
| **Health Check** | http://localhost:8001/health/live | Backend liveness probe |

## Environment Configuration

### Backend Environment (`backend/.env`)

**Key settings for development:**
- `DATABASE_URL=sqlite:///./atom_dev.db` — SQLite (default, zero setup)
- `SECRET_KEY=<openssl rand -base64 48>` — required for persistent JWTs
- `BYPASS_RATE_LIMIT=1` — lift rate limits for dev (set by `make backend`)
- LLM providers are optional — server boots without any (LLM features disabled until configured via Settings > AI or `.env`)

### Frontend Environment (`frontend-nextjs/.env.local`)

Auto-created with:
```env
NEXT_PUBLIC_API_URL=http://localhost:8001
NEXT_PUBLIC_APP_NAME=ATOM Platform
```

## Troubleshooting

### Backend Issues

**Problem: "Module not found" errors**
```bash
# From the repository root
make backend
```

**Problem: Port 8001 already in use**
`make dev` and `make backend` stop before launching when a configured port is
already in use. Check whether Atom is already running in another terminal. To
use other ports, choose two different unused ports and use the same pair when
loading the sample.

```bash
BACKEND_PORT=8101 FRONTEND_PORT=3101 make dev
# Second terminal:
make sample PORT=8101 FE_PORT=3101
```
Open http://localhost:3101.

**Problem: `Could not import module "main"`**
- There is no `backend/main.py`. Use `main_api_app:app` (full app) or `minimal_app:app` (smoke).

**Problem: Database errors**
- Confirm the app is using the database you expect (`DATABASE_URL`, startup
  logs, and a root-vs-`backend/` launch can resolve different relative paths).
- Preserve the SQLite file and any `-wal`/`-shm` sidecars, or use the existing
  snapshot under `backend/data/backups/` (see `core/db_safety`).
- Restore that snapshot or run the migration for the missing schema family.
  Do not assume a blanket Alembic upgrade is safe, and do not drop/reseed a
  working database. Only a disposable test world may be recreated; see
  [Troubleshooting](../getting_started/TROUBLESHOOTING.md#database-issues).

### Frontend Issues

**Problem: `npm install` fails with peer-dep conflicts**
```bash
cd frontend-nextjs
npm install --legacy-peer-deps
```

**Problem: Frontend can't reach backend**
1. Verify backend: `curl http://localhost:8001/health/live`
2. Check `frontend-nextjs/.env.local`: `NEXT_PUBLIC_API_URL=http://localhost:8001`
3. Restart the frontend dev server after editing `.env.local`

### Common Issues

**Problem: Virtual environment activation fails**
```bash
cd backend
rm -rf venv
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Development Workflow

### Making Changes

1. **Backend changes**: Edit Python files in `backend/`
   - FastAPI auto-reloads on file changes (`--reload` flag)
   - Check terminal for errors

2. **Frontend changes**: Edit files in `frontend-nextjs/`
   - Next.js hot-reloads automatically
   - Check browser console for errors

### Running Tests

**Backend:**
```bash
make test               # unit tests
# or
cd backend && pytest tests/ -q --tb=short
```

**E2E UI:**
```bash
make test-e2e           # E2E journey suite
# or
cd backend/tests/e2e_ui && ./scripts/start-e2e-env.sh && pytest -v -n 4
```

**Frontend:**
```bash
cd frontend-nextjs && npm test
```

### Type Checking

**Backend (mypy):**
```bash
cd backend && mypy --config-file mypy.ini core/ api/
```

**Frontend (TypeScript):**
```bash
cd frontend-nextjs && npx tsc --noEmit
```

## Architecture Overview

```
ATOM Platform
├── backend/              # Python 3.11 + FastAPI API server
│   ├── main_api_app.py  # Main entry point (v8.0.0, 197 routers)
│   ├── minimal_app.py   # Smoke subset (~125 routes)
│   ├── core/            # Core business logic
│   ├── api/             # Route handlers
│   ├── tools/           # Agent tools
│   ├── integrations/    # 44+ integrations
│   ├── llm/             # LLM providers, BYOK, gateway
│   ├── tests/           # 1250+ test files
│   └── requirements.txt # Python dependencies
│
└── frontend-nextjs/     # Next.js 16.2.2 (Pages Router)
    ├── pages/           # Next.js pages (Pages Router)
    ├── components/      # React 18.3 components
    ├── hooks/           # Custom hooks
    ├── lib/             # Utilities
    └── package.json     # Node.js dependencies
```

## Next Steps

1. **Configure API Keys**: Update `backend/.env` with your actual API keys
2. **Explore API**: Visit http://localhost:8001/docs
3. **Test Features**: Try creating workflows, integrations, etc.
4. **Read the docs**: [Documentation Index](../INDEX.md)

## Getting Help

- Check the [API Documentation](http://localhost:8001/docs) when running
- Review error messages in terminal output
- Read `CLAUDE.md` in the repo root for the engineering reference
- File issues at https://github.com/rush86999/atom/issues

---

*Last Updated: August 2026*
