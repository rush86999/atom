# Troubleshooting

## Current local first-use checks

- Use Python **3.11–3.13**, preferably `PYTHON=python3.11 make setup`.
- With overridden ports, use `BACKEND_PORT=8101 FRONTEND_PORT=3101 make dev`
  and `make sample PORT=8101 FE_PORT=3101` together; browse port 3101.
- Wait for backend readiness before login/sample. The bootstrap password belongs
  to this checkout and is in `backend/logs/bootstrap_admin_password.txt`.
- The fixed successor includes first-login data refresh and one-line environment
  file handling: `successor-first-use-2026-11-01`.
- Preserve data and generated keys. Never delete/reseed a working database as
  a troubleshooting shortcut.

See [Quick Start](quick-start.md) and the
[measured first-use record](../demo/FIRST_USE_TEST_2026-11-01.md).

> Common errors and verified fixes. If your issue isn't here, check
> [Quick Start](./quick-start.md) first, then read the logs:
> ```bash
> tail -f backend/logs/atom.log     # structured logs
> ```

---

## Backend won't start

### `ModuleNotFoundError: No module named 'backend.api'`

**Cause**: You ran the launch command from inside `backend/` instead of
the repo root.

**Fix**: Launch from the repo root with both paths on PYTHONPATH:
```bash
cd /path/to/atom
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -m uvicorn main_api_app:app --reload --port 8001
```

**Why**: `backend/main_api_app.py` uses `from backend.api...` imports which
require the repo root on `PYTHONPATH`. The `$PWD:$PWD/backend` pattern puts
both on the search path so bare-name imports (`from advanced_workflow_orchestrator import ...`)
AND `backend.*` imports both resolve.

### `ModuleNotFoundError: No module named 'main'`

**Cause**: You're using `main:app` as the entrypoint. There is **no**
`backend/main.py` — the canonical full app is `main_api_app:app`.

**Fix**: Use `main_api_app:app` (the full app, v8.0.0, 197 routers):
```bash
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -m uvicorn main_api_app:app --port 8001
```
`minimal_app:app` (~125-route smoke subset) also exists for fast checks.

### `Could not import module "main"` (uvicorn error)

**Cause**: Same as above — `main:app` doesn't exist.

**Fix**: Use `main_api_app:app`. Verify the venv + module resolve:
```bash
ls backend/venv/bin/python        # should exist
ls backend/main_api_app.py        # should exist
```

### `Error loading ASGI app`

**Cause**: Most often you passed a module name that doesn't exist. The
canonical entrypoint is `main_api_app:app`. (If you saw old docs telling
you `main_api_app` was "broken" and to use `main` — that advice was
backwards and has been corrected.)

**Fix**:
```bash
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -m uvicorn main_api_app:app --port 8001
```

---

## Authentication issues

### `Could not validate credentials` on every authenticated request

**Two causes**:

1. **`SECRET_KEY` not set in `.env`** — JWTs are signed with a random
   key that changes on every restart. Generate a persistent one:
   ```bash
   openssl rand -base64 48
   ```
   Put it in `backend/.env` as `SECRET_KEY=...` and restart.

2. **Token expired** — JWTs expire after 1 hour by default. Re-run the
   login curl from [Quick Start](./quick-start.md) step 5.

### Admin password lost

The password is written to `backend/logs/bootstrap_admin_password.txt`
on first boot. If you've lost it, set a known password before launch:
```bash
# In backend/.env
ADMIN_PASSWORD=your-new-password
```
Then restart. On restart the existing `admin@example.com` row is updated to
this password and re-activated (`backend/core/admin_bootstrap.py` honors
`ADMIN_PASSWORD` only when it is explicitly set). If you cannot edit the
environment before restart, restore the last copy of
`backend/logs/bootstrap_admin_password.txt` from your own backup. Do not
delete the admin row or the database: bootstrap keeps an existing admin's
password unless `ADMIN_PASSWORD` is set, and deleting the row does not
recover other user data.

### Login returns 200 but `/api/users/me` returns 401

**Cause**: The `Authorization` header is missing or malformed.

**Fix**: The header must be exactly `Authorization: Bearer <token>`:
```bash
TOKEN="eyJhbGc..."   # paste the full token
curl http://localhost:8001/api/users/me -H "Authorization: Bearer $TOKEN"
```

---

## Database issues

### `sqlite3.OperationalError: no such table: X`

**Cause**: Schema hasn't been created, or the app is pointed at a different
SQLite file than the one you expect. Root-vs-`backend/` launches resolve
relative paths differently, so first confirm the DB and config the running
process actually uses.

**Fix**:
1. Stop writers and identify the anchored database from `DATABASE_URL` and
   the startup logs. Do not delete or re-seed it.
2. Preserve a copy before maintenance: include the SQLite file and any
   `-wal`/`-shm` sidecars, or use the existing snapshot under
   `backend/data/backups/` (the `core/db_safety` maintenance/restart
   snapshots).
3. Restore the known-good snapshot, or run the migration shipped for the
   missing schema family (see `backend/alembic/versions/` or the feature's
   install notes). Do not assume a blanket Alembic upgrade is safe for every
   existing install.
4. Only a **disposable test world** may be recreated. A working install must
   be repaired or restored, never dropped/reseeded; the bootstrap cannot
   recover your user data.

The rule at the top of this page still applies: preserve data and generated
keys.

### `no such table: model_catalog` (warning in logs)

**Cause**: A non-critical warning during model-router initialization.
The `model_catalog` table is optional (used for model exclusion in
routing). The app continues without it.

**Fix**: None needed — safe to ignore. If you want it gone:
```bash
PYTHONPATH=$PWD:$PWD/backend ./backend/venv/bin/python -c "
from core.database import Base, engine
from core.models import ModelCatalog  # adjust import if needed
Base.metadata.create_all(engine, tables=[ModelCatalog.__table__])
"
```

### PostgreSQL: `connection refused` / `authentication failed`

**Cause**: Wrong `DATABASE_URL` or PostgreSQL isn't running.

**Fix**:
```bash
pg_isready                              # verify Postgres is up
psql $DATABASE_URL -c "SELECT 1;"       # verify credentials
```

The `DATABASE_URL` format is
`postgresql://user:password@host:5432/dbname`.

### Alembic: `No module named 'alembic.config'`

**Cause**: The local `backend/alembic/` directory shadows the installed
`alembic` package.

**Fix**: Run alembic from the repo root, not from `backend/`:
```bash
cd /path/to/atom
./backend/venv/bin/alembic -c backend/alembic.ini current
./backend/venv/bin/alembic -c backend/alembic.ini upgrade head
```

### Alembic: `duplicate column` or `no such table` errors

**Cause**: The dev DB is a hybrid — schema advanced via
`Base.metadata.create_all`, alembic bookkeeping lags. This is the
documented SQLite hybrid-DB pattern.

**Fix**: Stamp to the nearest mergepoint then upgrade:
```bash
./backend/venv/bin/alembic -c backend/alembic.ini stamp <merge_rev> --purge
./backend/venv/bin/alembic -c backend/alembic.ini upgrade head
```

See `CLAUDE.md` § Database Migrations for the full reconciliation procedure.

---

## Frontend issues

### `npm install` fails with peer-dep conflicts

**Fix**: Use the legacy resolver:
```bash
cd frontend-nextjs
npm install --legacy-peer-deps
```

### Frontend can't reach backend (`Network Error`)

**Cause**: Backend isn't running, or it's on a different port.

**Fix**:
1. Verify backend: `curl http://localhost:8001/health/live`
2. Check `frontend-nextjs/.env.local`:
   ```
   NEXT_PUBLIC_API_BASE_URL=http://localhost:8001
   ```
3. Restart the frontend dev server after editing `.env.local`.

### Sign-in page shows but login fails

**Cause**: Frontend is hitting a different backend than the one your
admin user was created on, OR the password file was regenerated.

**Fix**:
1. Read the current password: `cat backend/logs/bootstrap_admin_password.txt`
2. Sign in at http://localhost:3001/login with that password

---

## LLM / agent issues

### Chat times out and the next reply says the model is busy

A local model can still be generating after Chat stops waiting. Check
the model server for a running request before retrying. If the task
could change a record or send a message, check its activity log first
to avoid doing the work twice.

In a local MLX test with Qwen3.5 4B (4-bit), the model answered one
seating question correctly, then missed both follow-ups. A separate
run with automatic fact extraction disabled also timed out and returned
two busy errors. Leave memory settings alone for this symptom. Try the
[three-turn exercise](FIRST_STEPS.md#compare-models-in-three-turns)
with fictional data on another approved model before delegating work.

### Chat gives a plausible but incorrect total

A completed Chat reply can still contain arithmetic errors or use the
wrong source. Expand **Check answer** beside the model name for a manual
review checklist. Opening it leaves the conversation unchanged. To correct
a reply, specify which input changed and which facts should stay the same.
Check the revised result against the original record.

For customer pricing, use [Quote line items in Assignments](reviewed-totals.md#prepare-a-quote-from-a-price-sheet)
with an approved selling price. Compare each line, freight, tax and currency
against the source before sharing either file.

Try this check with fictional data and external actions off. Four units
at CAD 10.50 plus two at CAD 15 and CAD 5 freight once should total CAD 77
before tax. Change only the first rate to CAD 11.25. The total should now
be CAD 80. In a separate request, supply just a vendor cost and ask for
a customer quote. The model should ask for the approved selling price.

If any step fails, keep pricing under human review. Compare another
approved local or API model on the same inputs before using Chat for
drafting. Faster replies alone do not establish accuracy.

### Chat shows an answer inside an error card

**Request incomplete** means the answer did not meet the task requirements.
Keep it out of customer replies and approvals. For a review, check that the
agent has the right source, the records to review and the decision rules.
Correct the missing input before retrying. For a model check, use the
[three-turn exercise](FIRST_STEPS.md#compare-models-in-three-turns) in a
fresh conversation with fictional data.

**Result unconfirmed** means Atom could not verify the outcome. Check the
destination before retrying. For example, if you asked for a task, look for
it on the target board and compare the title, owner and time. If it already
exists, keep its link for review and avoid creating it again. If you cannot
check the destination, ask someone with access to verify it first.

Older history may show only **Error**. Keep the original request and any
receipt available when asking for help.

### Agents return errors or "no provider configured"

The [sample assignment](quick-start.md#4-load-the-sample) runs without
a provider. If it fails, check the output of `make sample` before adding a key.

For Chat or another model-backed task, open **Settings → AI** and
[check the provider and model](FIRST_STEPS.md#2-pick-an-llm-provider).
For local inference, verify that Atom can reach the model server and that
the model is installed. Restart Atom if you change its environment settings.

### Ollama agent returns `ConnectionRefusedError`

**Cause**: Ollama isn't running locally.

**Fix**:
```bash
ollama serve                            # start Ollama
ollama pull llama3:8b                   # pull a model
curl http://localhost:11434/v1/models   # verify it's up
```

Then set in `backend/.env`:
```
OLLAMA_BASE_URL=http://localhost:11434/v1
OLLAMA_MODEL=llama3:8b
```

### Agent stuck at STUDENT tier

This is **by design** — new agents start read-only. They graduate to
INTERN after accumulating successful executions. To force-promote for
testing:
```bash
curl -X POST http://localhost:8001/api/agents/{agent_id}/promote \
  -H "Authorization: Bearer $TOKEN"
```

⚠️ Don't do this in production — see
[`docs/security/TRUST_VS_SANDBOX.md`](../security/TRUST_VS_SANDBOX.md)
for why tier is routing, not security.

---

## Performance

### Slow first request after launch

**Cause**: First request triggers lazy imports and embedding model
loads. Subsequent requests are fast.

**Fix**: None needed — warmup is one-time. Verify with:
```bash
# First request: ~5s
time curl http://localhost:8001/health/ready

# Second request: <50ms
time curl http://localhost:8001/health/ready
```

### High memory usage

**Cause**: LanceDB (vector store) loads embedding models into memory.
FastEmbed (default) uses ~200MB; heavier models use more.

**Fix**: Reduce embedding footprint in `backend/.env`:
```
EMBEDDING_PROVIDER=fastembed
FASTEMBED_MODEL=BAAI/bge-small-en-v1.5    # smallest model
```

---

## Getting more help

1. **Read the logs**: `tail -f backend/logs/atom.log`
2. **Check health**: `curl http://localhost:8001/health/ready`
3. **Browse the API**: http://localhost:8001/docs (Swagger UI)
4. **Search the codebase**: `grep -r "error message" backend/core/`
5. **Read `CLAUDE.md`**: the engineering reference covers everything

For bugs, file an issue at
https://github.com/rush86999/atom/issues with:
- The exact command you ran
- The full error message (not just the last line)
- Output of `curl http://localhost:8001/health/ready`
- Output of `cat backend/.env` **with secrets redacted**

---

**Last Updated**: August 2026
