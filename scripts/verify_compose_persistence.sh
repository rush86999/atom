#!/usr/bin/env bash
# Run only on a disposable runner. The published ports belong to this trial.
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo_root"

services=()
initialize_postgres=false
migration_rehearsal=false
check_frontend=true
production_frontend=false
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
    # Include the frontend so the production trial exercises the same browser
    # sign-in path as the Standard and Personal profiles, not only the backend
    # app_data volume.
    services=(postgres atom-backend atom-frontend)
    initialize_postgres=true
    migration_rehearsal=true
    check_frontend=true
    production_frontend=true
    # Production keeps the browser origin and web-auth origin operator
    # controlled and requires an explicit loopback opt-in. This disposable
    # same-host trial supplies the documented local values only when the caller
    # has not configured them.
    export NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-http://localhost:8001}"
    export NEXT_PUBLIC_ALLOW_LOOPBACK="${NEXT_PUBLIC_ALLOW_LOOPBACK:-1}"
    export NEXTAUTH_URL="${NEXTAUTH_URL:-http://localhost:3000}"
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
if [ "$production_frontend" = true ]; then
  : "${NEXTAUTH_SECRET:?NEXTAUTH_SECRET is required for production Compose web verification}"
fi

project="atom-persistence-$1-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
compose=(docker compose --env-file /dev/null -p "$project" \
  --project-directory . -f "$compose_file")
export BYOK_ENCRYPTION_KEY="$(openssl rand -base64 32)"

if [ "$1" = personal ]; then
  env -u OLLAMA_MODEL "${compose[@]}" config --format json |
    jq -e '(.services["atom-backend"].environment.OLLAMA_MODEL // null) == null' >/dev/null
  OLLAMA_MODEL=example:14b "${compose[@]}" config --format json |
    jq -e '.services["atom-backend"].environment.OLLAMA_MODEL == "example:14b"' >/dev/null
fi

# Verify the optional webhook base and product profile are injected only into
# atom-backend. These overrides are command-scoped so they neither persist in
# the environment nor touch any container.
ATOM_PUBLIC_WEBHOOK_BASE_URL=https://events.example.invalid/atom \
ATOM_PRODUCT_PROFILE=full \
  "${compose[@]}" config --format json |
  jq -e '
    def nonbackend:
      .services | to_entries[]
      | select(.key != "atom-backend")
      | (.value.environment // {});
    .services["atom-backend"].environment.ATOM_PUBLIC_WEBHOOK_BASE_URL == "https://events.example.invalid/atom"
    and .services["atom-backend"].environment.ATOM_PRODUCT_PROFILE == "full"
    and all(nonbackend; has("ATOM_PUBLIC_WEBHOOK_BASE_URL") | not)
    and all(nonbackend; has("ATOM_PRODUCT_PROFILE") | not)
  ' >/dev/null

# Defaults must render core with no callback. Empty command-scoped overrides
# keep this independent of any persistence environment supplied by the runner.
ATOM_PUBLIC_WEBHOOK_BASE_URL= \
ATOM_PRODUCT_PROFILE= \
  "${compose[@]}" config --format json |
  jq -e '
    .services["atom-backend"].environment.ATOM_PUBLIC_WEBHOOK_BASE_URL == ""
    and .services["atom-backend"].environment.ATOM_PRODUCT_PROFILE == "core"
  ' >/dev/null

# Recovery override must force scheduling off as a string while preserving the
# product profile. Command-scoped overrides must not leak ENABLE_SCHEDULER.
ENABLE_SCHEDULER=true ATOM_PRODUCT_PROFILE=full \
  "${compose[@]}" -f infra/docker-compose.recovery.yml config --format json |
  jq -e '
    def nonbackend:
      .services | to_entries[]
      | select(.key != "atom-backend")
      | (.value.environment // {});
    .services["atom-backend"].environment.ENABLE_SCHEDULER == "false"
    and .services["atom-backend"].environment.ATOM_PRODUCT_PROFILE == "full"
    and all(nonbackend; has("ENABLE_SCHEDULER") | not)
  ' >/dev/null

# Test-owned scratch only: the generated legacy override and the documented
# migration backup directory. Both are removed on exit, including on failure.
scratch_dirs=()
legacy_compose=()

setup_legacy_simulation() {
  local override_dir override_file
  override_dir=$(mktemp -d "${TMPDIR:-/tmp}/atom-prod-legacy-sim.XXXXXX")
  chmod 700 "$override_dir"
  scratch_dirs+=("$override_dir")
  override_file=$override_dir/docker-compose.legacy-sim.yml
  # !override replaces the base volume list instead of merging into it.
  # Without it the app_data entry survives the merge by container target, so
  # the container would no longer emulate a pre-app_data deployment.
  cat > "$override_file" <<'YAML'
services:
  atom-backend:
    volumes: !override
      - scheduler_data:/app/backend/scheduler-data
YAML
  legacy_compose=(docker compose --env-file /dev/null -p "$project" \
    --project-directory . -f "$compose_file" -f "$override_file")
}

cleanup() {
  local status=$?
  if [ "$status" -ne 0 ]; then
    "${compose[@]}" ps -a >&2 || true
  fi
  "${compose[@]}" down --volumes --remove-orphans >/dev/null || true
  if [ ${#scratch_dirs[@]} -gt 0 ]; then
    rm -rf -- "${scratch_dirs[@]}"
  fi
}
trap cleanup EXIT

if [ "$migration_rehearsal" = true ]; then
  setup_legacy_simulation
fi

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

read_data_marker() {
  "${compose[@]}" exec -T atom-backend python -c '
from pathlib import Path
print(Path("data/compose-persistence-marker").read_text())
'
}

# Rehearse the documented upgrade from a backend whose /app/backend/data lives
# in the container writable layer, before the regular marker pass runs. Every
# step uses the same isolated Compose project, PostgreSQL volume and image as
# the replacement; only the app_data mount differs.
run_migration_rehearsal() {
  local backup_count backup_dir existing_source
  local legacy_file_count legacy_image
  local old_backend old_backend_ids postgres_after postgres_before
  local replacement_backend replacement_image restored_count

  # The merged configurations must differ exactly where this rehearsal needs
  # them to: the replacement mounts app_data, the legacy simulation does not.
  "${compose[@]}" config --format json |
    jq -e '.services["atom-backend"].volumes | any(.target == "/app/backend/data")' >/dev/null
  "${legacy_compose[@]}" config --format json |
    jq -e '.services["atom-backend"].volumes | all(.target != "/app/backend/data")' >/dev/null

  postgres_before=$("${compose[@]}" ps -q postgres)
  test -n "$postgres_before"

  # 1. Legacy-shaped backend: same project, image and PostgreSQL volume, but
  #    no app_data mount.
  "${legacy_compose[@]}" up --build --detach --wait --wait-timeout 240 atom-backend

  # The synthetic account lives in PostgreSQL and must survive the migration.
  registered_id=$(account_id register)
  test -n "$registered_id"
  test "$(account_id login)" = "$registered_id"

  # 2. Synthetic marker written as the runtime user into the writable layer.
  legacy_marker=$(openssl rand -hex 16)
  "${legacy_compose[@]}" exec -T atom-backend python -c '
from pathlib import Path
import os
import sys
data_dir = Path("data").resolve()
assert str(data_dir) == "/app/backend/data", data_dir
assert os.getuid() == 1000, os.getuid()
assert not os.path.ismount("/app/backend/data"), "legacy data dir is a mount"
Path("data/compose-persistence-marker").write_text(sys.argv[1])
' "$legacy_marker"
  legacy_file_count=$("${legacy_compose[@]}" exec -T atom-backend sh -ec \
    'find /app/backend/data -type f | wc -l' | tr -d '[:space:]')

  # 3. Stop but retain the old container, then confirm the marker really is in
  #    the writable layer rather than a mounted volume.
  "${legacy_compose[@]}" stop -t 60 atom-backend
  old_backend_ids=$("${legacy_compose[@]}" ps -a -q atom-backend)
  if [ -z "$old_backend_ids" ]; then
    echo "no legacy atom-backend container for this Compose project" >&2
    return 1
  elif [ "$(printf '%s\n' "$old_backend_ids" | wc -l)" -ne 1 ]; then
    echo "refusing: expected one legacy atom-backend container, found:" >&2
    printf '%s\n' "$old_backend_ids" >&2
    return 1
  fi
  old_backend=$old_backend_ids
  existing_source=$(docker inspect "$old_backend" --format \
    '{{range .Mounts}}{{if eq .Destination "/app/backend/data"}}{{.Source}}{{end}}{{end}}')
  if [ -n "$existing_source" ]; then
    echo "legacy simulation unexpectedly mounts /app/backend/data at: $existing_source" >&2
    return 1
  fi
  legacy_image=$(docker inspect --format '{{.Image}}' "$old_backend")

  # 4. Copy into a fresh private directory, exactly as documented.
  backup_dir=$(mktemp -d "${TMPDIR:-/tmp}/atom-prod-app-data-backup.XXXXXX")
  chmod 700 "$backup_dir"
  scratch_dirs+=("$backup_dir")
  docker cp "$old_backend:/app/backend/data/." "$backup_dir/"
  test -d "$backup_dir"
  backup_count=$(find "$backup_dir" -type f | wc -l | tr -d '[:space:]')
  test "$backup_count" -ge 1
  test "$backup_count" = "$legacy_file_count"
  test "$(cat "$backup_dir/compose-persistence-marker")" = "$legacy_marker"
  echo "legacy files: $legacy_file_count; copied files: $backup_count; backup_dir=$backup_dir"

  # 5. Restore into empty app_data as the documented block does. The volume is
  #    test-owned and fresh; the copy refuses if it is not empty, and the final
  #    scoped Compose cleanup removes it.
  "${compose[@]}" run --rm --no-deps --user root -T \
    -v "$backup_dir:/restore:ro" \
    atom-backend sh -ec '
      test -z "$(ls -A /app/backend/data)" || {
        echo "refusing: app_data is not empty" >&2; exit 1; };
      cp -a /restore/. /app/backend/data/
      chown -R 1000:1000 /app/backend/data
    '

  # 6. Verify the restored tree as the runtime user before serving traffic.
  restored_count=$("${compose[@]}" run --rm --no-deps -T atom-backend sh -ec '
    test "$(id -u)" = 1000
    test -w /app/backend/data
    find /app/backend/data -type f | wc -l
  ' | tr -d '[:space:]')
  test "$restored_count" = "$backup_count"
  test "$("${compose[@]}" run --rm --no-deps -T atom-backend \
    sh -ec 'cat /app/backend/data/compose-persistence-marker')" = "$legacy_marker"

  # 7. Retire the retained legacy container and start the replacement from the
  #    same image id, against the same PostgreSQL container. The shared
  #    recreation below re-verifies the migrated marker and account.
  "${legacy_compose[@]}" rm --force --stop atom-backend >/dev/null
  "${compose[@]}" up --no-build --detach --wait --wait-timeout 240 postgres atom-backend
  replacement_backend=$("${compose[@]}" ps -q atom-backend)
  test -n "$replacement_backend"
  replacement_image=$(docker inspect --format '{{.Image}}' "$replacement_backend")
  test "$replacement_image" = "$legacy_image"
  postgres_after=$("${compose[@]}" ps -q postgres)
  test "$postgres_after" = "$postgres_before"
  test "$(account_id login)" = "$registered_id"
  test "$(read_data_marker)" = "$legacy_marker"
}

if [ "$initialize_postgres" = true ]; then
  # Initialization runs through the legacy-shaped file set in the prod variant
  # so it cannot create app_data before the rehearsal migrates into it.
  init_compose=("${compose[@]}")
  if [ "$migration_rehearsal" = true ]; then
    init_compose=("${legacy_compose[@]}")
  fi
  "${init_compose[@]}" up --detach --wait --wait-timeout 120 postgres
  "${init_compose[@]}" run --rm --no-deps --build -T atom-backend \
    python -m scripts.initialize_postgres
  # The initializer proves the connection works; assert explicitly that the
  # negotiated session is encrypted and that the server has TLS enabled. The
  # client policy itself is unchanged (production appends sslmode=require).
  "${init_compose[@]}" run --rm --no-deps -T atom-backend python -c '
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
if [ "$migration_rehearsal" = true ]; then
  run_migration_rehearsal
else
  if [ ${#services[@]} -eq 0 ]; then
    "${compose[@]}" up --build --detach --wait --wait-timeout 240
  else
    "${compose[@]}" up --build --detach --wait --wait-timeout 240 "${services[@]}"
  fi
  if [ "$check_frontend" = true ]; then
    check_web
  fi
fi
if [ "$production_frontend" = true ]; then
  # The migration rehearsal starts only the backend. Build the frontend before
  # the recreated full stack is started with --no-build, so the backend image
  # identity check below remains meaningful.
  "${compose[@]}" build atom-frontend
fi
# The migration rehearsal registers the account against the legacy backend so
# the same PostgreSQL row must be usable again afterwards.
if [ -z "${registered_id:-}" ]; then
  registered_id=$(account_id register)
fi
test "$(account_id login)" = "$registered_id"
if [ "$migration_rehearsal" = true ]; then
  # The migrated legacy marker is the shared value; do not overwrite it.
  marker=$legacy_marker
else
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
fi

first_backend=$("${compose[@]}" ps -q atom-backend)
test -n "$first_backend"
first_image=$(docker inspect --format '{{.Image}}' "$first_backend")
files_before=$("${compose[@]}" exec -T atom-backend \
  sh -ec 'find /app/backend/data -type f | wc -l' | tr -d '[:space:]')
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
# The recreation must reuse the image and retain every app_data file.
test "$(docker inspect --format '{{.Image}}' "$second_backend")" = "$first_image"
files_after=$("${compose[@]}" exec -T atom-backend \
  sh -ec 'find /app/backend/data -type f | wc -l' | tr -d '[:space:]')
test "$files_after" = "$files_before"
if [ "$check_frontend" = true ]; then
  check_web
fi
test "$(account_id login)" = "$registered_id"
if [ "$check_frontend" = true ]; then
  COMPOSE_TEST_PASSWORD="$password" python scripts/verify_compose_browser_login.py \
    "http://localhost:$frontend_port" "$backend" "$email" "$registered_id"
fi
retained_marker=$(read_data_marker)
test "$retained_marker" = "$marker"
if [ "$migration_rehearsal" = true ]; then
  echo "$1 Compose migration, account and app-data persistence verified across container recreation"
else
  echo "$1 Compose account and app-data persistence verified across container recreation"
fi
