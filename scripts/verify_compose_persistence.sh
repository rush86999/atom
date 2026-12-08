#!/usr/bin/env bash
# Run only on a disposable runner. The published ports belong to this trial.
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo_root"

services=()
initialize_postgres=false
check_frontend=true
case "${1:-}" in
  standard)
    compose_file=docker-compose.yml
    frontend_port=3000
    ;;
  personal)
    compose_file=docker-compose-personal.yml
    frontend_port=3001
    ;;
  prod)
    compose_file=infra/docker-compose.prod.yml
    frontend_port=3000
    # This case targets the backend app_data volume. Start only the services
    # needed to exercise account and app-data persistence; production frontend
    # routing is deployed and verified separately.
    services=(postgres atom-backend)
    initialize_postgres=true
    check_frontend=false
    ;;
  *)
    echo 'Usage: verify_compose_persistence.sh standard|personal|prod' >&2
    exit 2
    ;;
esac

if [ "$initialize_postgres" = true ]; then
  : "${SECRET_KEY:?SECRET_KEY is required for production Compose verification}"
  : "${JWT_SECRET_KEY:?JWT_SECRET_KEY is required for production Compose verification}"
fi

project="atom-persistence-$1-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
compose=(docker compose --env-file /dev/null -p "$project" \
  --project-directory . -f "$compose_file")
export BYOK_ENCRYPTION_KEY="$(openssl rand -base64 32)"
cleanup() {
  if [ "$?" -ne 0 ]; then
    "${compose[@]}" ps -a >&2 || true
  fi
  "${compose[@]}" down --volumes --remove-orphans >/dev/null
}
trap cleanup EXIT

backend=http://127.0.0.1:8001
frontend=http://127.0.0.1:$frontend_port
email=compose-persistence@example.com
password=$(openssl rand -hex 24)Aa1!
payload=$(jq -cn --arg email "$email" --arg password "$password"   '{email:$email, username:$email, password:$password, first_name:"Compose", last_name:"Persistence"}')

check_web() {
  local backend_profile frontend_profile
  for _ in $(seq 1 60); do
    if backend_profile=$(curl -fsS --max-time 4 "$backend/api/product/profile" 2>/dev/null) &&
      frontend_profile=$(curl -fsS --max-time 4 "$frontend/api/product/profile" 2>/dev/null); then
      if ! jq -en --argjson backend "$backend_profile" --argjson frontend "$frontend_profile"         '$backend == $frontend' >/dev/null; then
        echo 'Frontend and backend product profiles differ.' >&2
        return 1
      fi
      return 0
    fi
    sleep 2
  done
  # Probe from the frontend network without logging payloads, headers or origins.
  "${compose[@]}" exec -T atom-frontend node -e '
    const origin = process.env.BACKEND_URL;
    if (!origin) {
      console.error("Frontend backend probe: BACKEND_URL is missing");
      process.exit(1);
    }
    (async () => {
      try {
        const result = await fetch(new URL("/api/product/profile", origin), {
          redirect: "error", signal: AbortSignal.timeout(5000),
        });
        console.error("Frontend backend probe: HTTP", result.status);
      } catch (error) {
        const code = error.cause?.code;
        const known = ["ENOTFOUND", "EAI_AGAIN", "ECONNREFUSED", "ETIMEDOUT", "UND_ERR_CONNECT_TIMEOUT"];
        console.error("Frontend backend probe:", known.includes(code) ? code : "request failed");
      }
    })();
  ' >&2 || true
  local endpoint
  for endpoint in "$backend" "$frontend"; do
    curl -sS --max-time 4 -o /dev/null -w "$endpoint product profile: HTTP %{http_code}\n"       "$endpoint/api/product/profile" >&2 || true
  done
  return 1
}

account_id() {
  local action=$1 token
  token=$(curl -fsS --max-time 20 -H 'Content-Type: application/json' \
    -d "$payload" "$backend/api/auth/$action" |
    jq -er '.access_token | select(type == "string" and length > 0)') || return 1
  printf 'Authorization: Bearer %s\n' "$token" |
    curl -fsS --max-time 20 -H @- "$backend/api/auth/me" |
    jq -er --arg email "$email" 'select(.email == $email) | .id | select(type == "string" and length > 0)'
}

if [ "$initialize_postgres" = true ]; then
  "${compose[@]}" up --detach --wait --wait-timeout 120 postgres
  "${compose[@]}" run --rm --no-deps --build -T atom-backend \
    python -m scripts.initialize_postgres
  # The initializer proves the connection works; assert explicitly that the
  # negotiated session is encrypted and that the server has TLS enabled. The
  # client policy itself is unchanged (production appends sslmode=require).
  "${compose[@]}" run --rm --no-deps -T atom-backend python -c '
from sqlalchemy import text
from core.database import engine

with engine.connect() as conn:
    row = conn.execute(text(
        "SELECT ssl, version FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
    )).one()
    assert row.ssl is True, row
    assert conn.execute(text("SHOW ssl")).scalar() == "on"
    print("PostgreSQL TLS verified:", row.version)
'
fi
if [ ${#services[@]} -eq 0 ]; then
  "${compose[@]}" up --build --detach --wait --wait-timeout 240
else
  "${compose[@]}" up --build --detach --wait --wait-timeout 240 "${services[@]}"
fi
if [ "$check_frontend" = true ]; then
  check_web
fi
registered_id=$(account_id register)
test "$(account_id login)" = "$registered_id"
marker=$(openssl rand -hex 16)
"${compose[@]}" exec -T atom-backend python -c '
from pathlib import Path
import os
import sys
data_dir = Path("data").resolve()
assert str(data_dir) == "/app/backend/data", data_dir
assert os.getuid() == 1000, os.getuid()
Path("data/compose-persistence-marker").write_text(sys.argv[1])
' "$marker"

first_backend=$("${compose[@]}" ps -q atom-backend)
test -n "$first_backend"
# Remove the containers but retain the Compose volumes.
"${compose[@]}" down
if [ ${#services[@]} -eq 0 ]; then
  "${compose[@]}" up --no-build --detach --wait --wait-timeout 240
else
  "${compose[@]}" up --no-build --detach --wait --wait-timeout 240 "${services[@]}"
fi
second_backend=$("${compose[@]}" ps -q atom-backend)
test -n "$second_backend"
test "$first_backend" != "$second_backend"
if [ "$check_frontend" = true ]; then
  check_web
fi
test "$(account_id login)" = "$registered_id"
if [ "$check_frontend" = true ]; then
  COMPOSE_TEST_PASSWORD="$password" python scripts/verify_compose_browser_login.py \
    "http://localhost:$frontend_port" "$backend" "$email" "$registered_id"
fi
retained_marker=$("${compose[@]}" exec -T atom-backend python -c '
from pathlib import Path
print(Path("data/compose-persistence-marker").read_text())
')
test "$retained_marker" = "$marker"
echo "$1 Compose account and app-data persistence verified across container recreation"
