# Local Ports & OAuth Redirect Contract

The native development defaults were established after a September 2026 incident: the
frontend auto-incremented from 3000 to 3001 when another project held 3000,
and a Zoho OAuth flow landed on the *wrong project's* frontend (its 404 page)
while the token exchange still succeeded server-side.

## Canonical port map (atom, open-source/local)

| Port | Service      | Binding rule |
|------|--------------|--------------|
| 3000 | ATOM frontend (next dev) | **Default.** Start via `scripts/start_frontend.sh` — never bare `npm run dev` (auto-increments when busy) |
| 8001 | ATOM backend (uvicorn)   | Default via `scripts/restart_backend.sh` |
| 11434| Ollama                   | Ollama default. Model storage depends on local configuration. |

The frontend launcher accepts a positional port or `FRONTEND_PORT`. The
backend launcher accepts `PORT`. Both default origins above apply to the
native launchers. The personal Compose file publishes frontend port 3001 and
backend port 8001 on the host. Use the public origins for the installation
you actually run when configuring callbacks.

## The OAuth redirect contract

Browser-facing OAuth redirect URIs are registered in provider consoles
against **fixed ports**. That registration is a contract:

```
Provider console  --(redirect)-->  backend callback  --(token exchange)-->  FRONTEND_URL/oauth/success
   e.g. Zoho -> http://localhost:8001/api/v1/auth/oauth/zoho/callback
   e.g. Google -> http://localhost:3000/api/integrations/google-workspace/auth/callback
```

- **Backend callbacks** use `/api/v1/auth/oauth/<provider>/callback` on the
  public backend origin. After a successful exchange, the backend uses
  `FRONTEND_URL` for the success page.
- **Google Workspace frontend callback** forwards the browser to the Google
  backend callback using the configured Python API base URL. If you use this
  frontend callback in a provider registration, the browser must be able to
  reach both the frontend and the forwarded backend URL.

Set `FRONTEND_URL` to the actual browser-facing frontend origin. If a
registered callback origin changes, update the provider registration and the
app's redirect URI configuration to match.

## Fresh-installation checklist (correct/practical order)

1. **Backend first.** `scripts/restart_backend.sh` — it snapshots the DB,
   starts on 8001, and health-checks.
2. **Set `FRONTEND_URL`** in `backend/.env` to the frontend origin
   (`http://localhost:3000`).
3. **Register provider redirect URIs** (per provider console):
   - backend-callback apps: `http://localhost:8001/api/v1/auth/oauth/<provider>/callback`
   - Google Workspace frontend callback, if configured: `http://localhost:3000/api/integrations/google-workspace/auth/callback`
4. **Frontend via the launcher:** `scripts/start_frontend.sh` — it fails
   loudly if 3000 is taken (naming the conflicting process) instead of
   drifting, and identity-verifies what answers.
5. **Verify the loop:** open the app, run one OAuth connect; the browser
   must land on `http://localhost:3000/oauth/success?provider=<p>`. If you
   see a 404 from an unfamiliar app, a port collision is serving someone
   else's frontend — run `lsof -ti :3000` and check its cwd.

## Incident recovery (what we actually did)

1. `lsof -ti :3000` + `lsof -p <pid>` revealed atom-saas's next-server on
   3000 (ATOM had silently drifted to 3001).
2. Stopped both frontends; restarted ATOM's via the launcher on 3000;
   atom-saas restarts later on its own port.
3. `FRONTEND_URL` restored to `http://localhost:3000`, backend restarted.
4. Token exchange was never broken — only the landing page. Check
   `integration_tokens.updated_at` in `backend/data/atom.db` to confirm a
   reconnection landed even when the browser landed somewhere odd.
