# Getting Started

## Recommended path

1. [Quick start](quick-start.md): Python 3.11–3.13, local setup, login and sample.
2. [Verified workflows](../demo/VERIFIED_WORKFLOWS.md): teach, map, calculate,
   create documents and resume durable work.
   [Teach and correct a Canvas rule](canvas-rules.md) with a sample training roster.
3. [Measured first use](../demo/FIRST_USE_TEST_2026-11-01.md): about 5 min 15 s
   with warm package caches; cold-install timing remains a target.
4. [Acceptance and repaired successor](../acceptance/SUCCESSOR_RELEASE_2026-11-01.md):
   use `successor-first-use-2026-11-01` for the fixed snapshot.

Other installation variants below are reference material; they were not all
requalified by the local first-use campaign.

Quick start guides, installation options, and first steps with Atom.

## 📚 Quick Navigation

### Essential Guides (verified working August 2026)
- **[Quick Start](quick-start.md)** ⭐ — Fastest path to a running local server (start here)
- **[First Steps](FIRST_STEPS.md)** — What to do after the server is running
- **[Troubleshooting](TROUBLESHOOTING.md)** — Common errors and fixes
- **[Installation](INSTALLATION.md)** — Complete installation guide (pip + Docker variants)
- **[Personal Edition (Docker)](../operations/personal-edition.md)** — Single-user SQLite compose stack
- **[Install script](../../scripts/quickstart.sh)** — Automated one-shot bootstrap

## 🚀 Quick Start

### Option 1: Native (SQLite, no external DB) ⭐ RECOMMENDED for first-run

**Verified working August 2026.** See [quick-start.md](./quick-start.md) for
the full version; the essentials:

```bash
git clone https://github.com/rush86999/atom.git
cd atom

# Backend deps
cd backend && python3.11 -m venv venv && ./venv/bin/pip install -r requirements.txt

# Frontend deps
cd ../frontend-nextjs && npm install --legacy-peer-deps && cd ..

# Configure (edit backend/.env with DATABASE_URL, SECRET_KEY, an LLM key)
cp backend/.env.example backend/.env

# Launch backend (FROM REPO ROOT — main_api_app.py uses backend.* imports;
# main_api_app:app is the FULL app, 197 routers)
PYTHONPATH=$PWD:$PWD/backend BYPASS_RATE_LIMIT=1 \
  ./backend/venv/bin/python -m uvicorn main_api_app:app --reload --port 8001

# In a second terminal: frontend
cd frontend-nextjs && npm run dev -- -p 3001
```

- **Frontend (UI)**: http://localhost:3001
- **Backend API**: http://localhost:8001
- **API docs (Swagger)**: http://localhost:8001/docs
- **Admin password**: auto-generated at `backend/logs/bootstrap_admin_password.txt` (mode 0600)

### Option 2: Docker

```bash
git clone https://github.com/rush86999/atom.git
cd atom
cp .env.example .env   # fresh checkout only; do not overwrite an existing .env
# edit: generate SECRET_KEY/JWT_SECRET_KEY/BYOK_ENCRYPTION_KEY
docker compose -f docker-compose-personal.yml up -d --build
```

`docker-compose-personal.yml` is the single-user SQLite stack (no Postgres/Redis).
The backend Dockerfile runs `main_api_app:app` (the full app), mapped to host
port 8001. Frontend on :3001. For the full production stack (Postgres + Redis +
piece-engine), use `docker-compose.yml`.

### Option 3: DigitalOcean (1 click)
[![Deploy to DO](https://www.deploytodo.com/do-btn-blue.svg)](https://cloud.digitalocean.com/apps/new?repo=https://github.com/rush86999/atom/tree/main&config=deploy/digitalocean/app.yaml)

## 📋 What You'll Need

### Requirements
- **Python**: 3.11+
- **Node.js**: 20.9+ (Node 22 LTS recommended), **npm**: 9+
- **Database**: SQLite (default — zero setup) or PostgreSQL (production)
- **Optional**: Docker for containerized deployment

### LLM Providers (optional)
The server boots without any API key — LLM features are disabled until you
configure a provider. Options:
- **OpenCode Go** (recommended): `OPENCODE_API_KEY=...` (low-cost subscription)
- **Any BYOK key**: add via Settings > AI after launch, no `.env` change needed
- **Ollama** (free, local): `ATOM_LOCAL_ONLY=true` + `OLLAMA_BASE_URL=http://localhost:11434/v1`
- **Direct env key**: set `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, etc. in `.env`

## 🎯 First Steps After Install

See **[FIRST_STEPS.md](./FIRST_STEPS.md)** for the full walkthrough. Summary:

1. **Confirm auth**: login → get JWT → `/api/users/me`
2. **Pick an LLM provider**: edit `backend/.env`, restart
3. **Create your first agent**: `POST /api/agents`
4. **Try a workflow**: `POST /api/agent/route`
5. **Open the UI**: http://localhost:3001/login

## 🔧 Configuration

### Minimum required env vars (backend/.env)
```bash
DATABASE_URL=sqlite:///./atom_dev.db
SECRET_KEY=<run: openssl rand -base64 48>   # MUST be set or JWTs reset on restart
```

LLM keys are optional — the server boots without any. See the LLM Providers
section above for options, or add a key via Settings > AI after launch.

A complete template with all options is at `backend/.env.example` (every var
has a working default). The full reference — every variable, its default, and
what it does — is at [`docs/reference/ENVIRONMENT_VARIABLES.md`](../reference/ENVIRONMENT_VARIABLES.md).

## ❓ Troubleshooting

See **[TROUBLESHOOTING.md](./TROUBLESHOOTING.md)** for the full guide. Most common:

| Error | Fix |
|-------|-----|
| `ModuleNotFoundError: No module named 'backend.api'` | Run uvicorn from repo root with `PYTHONPATH=$PWD:$PWD/backend` |
| `ModuleNotFoundError: No module named 'main'` | Use `main_api_app:app` (full app) or `minimal_app:app` (smoke). There is no `backend/main.py`. |
| `Could not validate credentials` | `SECRET_KEY` not set — tokens reset on restart |
| Admin password lost | Read `backend/logs/bootstrap_admin_password.txt` or set `ADMIN_PASSWORD` in `.env` |
| Port in use | Use a different `--port` (e.g. `--port 8002`); update `frontend-nextjs/.env.local`'s `NEXT_PUBLIC_API_URL` to match |

## 📖 Next Steps

- **[User Guide Index](../USER_GUIDE_INDEX.md)** — Complete user documentation
- **[Agent System](../agents/README.md)** — Learn about agents
- **[Architecture](../architecture/README.md)** — How the pieces fit
- **[Execution Sandbox Layer](../architecture/SANDBOX_LAYER.md)** — How blast radius is bounded
- **[LLM Providers Guide](../guides/LLM_PROVIDERS.md)** — All providers, setup, costs
- **[OpenCode Go Provider](../guides/OPENCODE_GO_PROVIDER.md)** — Low-cost subscription gateway
- **[Development Setup](../development/DEVELOPMENT_SETUP.md)** — For contributors
- **[Operations](../operations/README.md)** — Deployment and monitoring

## 📖 Related Documentation

- **Installation** — Detailed installation (`INSTALLATION.md`)
- **[Development](../development/README.md)** — Development setup
- **`CLAUDE.md`** (repo root) — Engineering reference

---

*Last Updated: August 2026*

