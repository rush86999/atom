#!/usr/bin/env bash
# Run only on a disposable runner. The published ports belong to this trial.
set -euo pipefail

case "${1:-}" in
  standard) compose_file=docker-compose.yml; frontend_port=3000 ;;
  personal) compose_file=docker-compose-personal.yml; frontend_port=3001 ;;
  *) echo 'Usage: verify_compose_persistence.sh standard|personal' >&2; exit 2 ;;
esac

project="atom-volume-restore-$1-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
compose=(docker compose --env-file /dev/null -p "$project" -f "$compose_file")
source_compose=("${compose[@]}")
restore_dir=$(mktemp -d "${RUNNER_TEMP:?}/atom-volume-restore.XXXXXX")
override="$restore_dir/restore.yml"
export BYOK_ENCRYPTION_KEY="$(openssl rand -base64 32)"
cleanup() {
  if [ "$?" -ne 0 ]; then
    "${compose[@]}" ps -a >&2 || true
  fi
  "${compose[@]}" down --remove-orphans >/dev/null || true
  "${source_compose[@]}" down --remove-orphans >/dev/null || true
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

"${compose[@]}" up --build --detach --wait --wait-timeout 240
check_web
registered_id=$(account_id register)
test "$(account_id login)" = "$registered_id"
marker=$(openssl rand -hex 16)
"${compose[@]}" exec -T atom-backend python -c '
from pathlib import Path
import sys
Path("data/compose-persistence-marker").write_text(sys.argv[1])
' "$marker"

first_backend=$("${compose[@]}" ps -q atom-backend)
test -n "$first_backend"
backend_image=$(docker inspect --format '{{.Image}}' "$first_backend")
scheduler_marker=$(openssl rand -hex 16)
"${compose[@]}" exec -T atom-backend python -c '
from pathlib import Path
import sys
Path("/app/backend/scheduler-data/restore-marker").write_text(sys.argv[1])
' "$scheduler_marker"

# Stop all services cleanly before copying physical database and file volumes.
"${source_compose[@]}" down --timeout 45
case "$1" in
  standard) volume_keys=(postgres_data app_data scheduler_data) ;;
  personal) volume_keys=(atom-personal-data scheduler_data) ;;
esac
printf 'volumes:\n' > "$override"
for key in "${volume_keys[@]}"; do
  original="${project}_${key}"
  restored="${project}_restore_${key}"
  test "$(docker volume inspect --format '{{index .Labels "com.docker.compose.project"}}' "$original")" = "$project"
  test "$(docker volume inspect --format '{{index .Labels "com.docker.compose.volume"}}' "$original")" = "$key"
  if docker volume inspect "$restored" >/dev/null 2>&1; then
    echo "Restore volume already exists: $restored" >&2
    exit 1
  fi
  docker volume create \
    --label "atom.restore.trial=$project" \
    --label "com.docker.compose.project=$project" \
    --label "com.docker.compose.volume=$key" "$restored" >/dev/null
  printf '  %s:\n    name: %s\n' "$key" "$restored" >> "$override"

  archive="$restore_dir/$key.tar"
  docker run --rm --network none --user 0 --entrypoint tar \
    --mount "type=volume,src=$original,dst=/volume,readonly" "$backend_image" \
    -C /volume -cpf - . > "$archive"
  test -s "$archive"
  digest=$(sha256sum "$archive" | cut -d " " -f 1)
  test -n "$digest"
  docker run --rm -i --network none --user 0 --entrypoint tar \
    --mount "type=volume,src=$restored,dst=/volume" "$backend_image" \
    -C /volume -xpf - < "$archive"
  docker run --rm -i --network none --user 0 --entrypoint tar \
    --mount "type=volume,src=$restored,dst=/volume,readonly" "$backend_image" \
    -C /volume -dpf - < "$archive"
  test "$(sha256sum "$archive" | cut -d " " -f 1)" = "$digest"
  echo "Backup and fresh-volume content comparison passed for $key"
done
compose+=(-f "$override")
for key in "${volume_keys[@]}"; do
  "${compose[@]}" config --format json | jq -e --arg key "$key" \
    --arg expected "${project}_restore_${key}"     '.volumes[$key].name == $expected and (.volumes[$key].external != true)' >/dev/null
done
"${compose[@]}" up --no-build --detach --wait --wait-timeout 240
second_backend=$("${compose[@]}" ps -q atom-backend)
test -n "$second_backend"
test "$first_backend" != "$second_backend"
docker inspect "$second_backend" | jq -e --arg data "${project}_restore_atom-personal-data" \
  --arg scheduler "${project}_restore_scheduler_data"   '.[0].Mounts | any(.Name == $data and .Destination == "/app/backend/data")
    and any(.Name == $scheduler and .Destination == "/app/backend/scheduler-data")' >/dev/null
check_web
test "$(account_id login)" = "$registered_id"
COMPOSE_TEST_PASSWORD="$password" python scripts/verify_compose_browser_login.py \
  "http://localhost:$frontend_port" "$backend" "$email" "$registered_id"
retained_marker=$("${compose[@]}" exec -T atom-backend python -c '
from pathlib import Path
print(Path("data/compose-persistence-marker").read_text())
')
test "$retained_marker" = "$marker"
restored_scheduler_marker=$("${compose[@]}" exec -T atom-backend python -c '
from pathlib import Path
print(Path("/app/backend/scheduler-data/restore-marker").read_text())
')
test "$restored_scheduler_marker" = "$scheduler_marker"
echo "$1 Compose recovery verified from offline backups on fresh application, database and scheduler volumes"
