#!/usr/bin/env bash
set -euo pipefail
root=$(mktemp -d "${RUNNER_TEMP}/atom-pg-standby.XXXXXX")
container=$(docker run --detach --network none postgres:16.16-bookworm sleep infinity)
cleanup() {
    docker rm --force "$container" >/dev/null
}
trap cleanup EXIT

postgres() {
    docker exec --user postgres "$container" "$@"
}
sql() {
    local port=$1 query=$2
    postgres psql -X -h 127.0.0.1 -p "$port" -d postgres -v ON_ERROR_STOP=1 -Atqc "$query"
}

primary=55431
standby=55432
postgres initdb -D /tmp/atom-primary -A trust --no-locale >/dev/null
postgres pg_ctl -D /tmp/atom-primary -l /tmp/atom-primary.log \
    -o "-h 127.0.0.1 -p $primary -c wal_level=replica -c max_wal_senders=4" -w start
sql "$primary" 'CREATE TABLE promotion_probe (name text PRIMARY KEY); INSERT INTO promotion_probe VALUES ('"'"'baseline'"'"');'
postgres pg_basebackup -h 127.0.0.1 -p "$primary" -D /tmp/atom-standby -R -Xs
postgres pg_ctl -D /tmp/atom-standby -l /tmp/atom-standby.log \
    -o "-h 127.0.0.1 -p $standby" -w start
test "$(sql "$standby" 'SELECT pg_is_in_recovery()')" = t
test "$(sql "$standby" 'SELECT name FROM promotion_probe')" = baseline
if sql "$standby" "INSERT INTO promotion_probe VALUES ('standby_write')" > "$root/standby-write.log" 2>&1; then
    exit 1
fi
grep -Fq 'read-only transaction' "$root/standby-write.log"

sql "$primary" "INSERT INTO promotion_probe VALUES ('committed_before_loss')"
sql "$primary" "BEGIN; INSERT INTO promotion_probe VALUES ('rolled_back'); ROLLBACK;"
marker=$(sql "$primary" 'SELECT pg_current_wal_flush_lsn()')
caught_up=false
for attempt in {1..60}; do
    if [[ "$(sql "$standby" "SELECT pg_last_wal_replay_lsn() >= '$marker'::pg_lsn")" == t ]]; then
        caught_up=true
        break
    fi
    sleep 1
done
test "$caught_up" = true
test "$(sql "$standby" "SELECT count(*) FROM promotion_probe WHERE name='committed_before_loss'")" = 1

postgres pg_ctl -D /tmp/atom-primary -m immediate -w stop
if postgres pg_isready -h 127.0.0.1 -p "$primary"; then exit 1; fi
postgres pg_ctl -D /tmp/atom-standby -w promote
test "$(sql "$standby" 'SELECT pg_is_in_recovery()')" = f
test "$(sql "$standby" "SELECT count(*) FROM promotion_probe WHERE name='committed_before_loss'")" = 1
test "$(sql "$standby" "SELECT count(*) FROM promotion_probe WHERE name='rolled_back'")" = 0
sql "$standby" "INSERT INTO promotion_probe VALUES ('committed_after_promotion')"
test "$(sql "$standby" 'SELECT count(*) FROM promotion_probe')" = 3
if postgres pg_isready -h 127.0.0.1 -p "$primary"; then exit 1; fi
postgres pg_ctl -D /tmp/atom-standby -m immediate -w stop
postgres pg_ctl -D /tmp/atom-standby -l /tmp/atom-standby.log \
    -o "-h 127.0.0.1 -p $standby" -w start
test "$(sql "$standby" 'SELECT pg_is_in_recovery()')" = f
test "$(sql "$standby" "SELECT string_agg(name, ',' ORDER BY name) FROM promotion_probe")" = \
    baseline,committed_after_promotion,committed_before_loss
if postgres pg_isready -h 127.0.0.1 -p "$primary"; then exit 1; fi
version=$(sql "$standby" 'SHOW server_version')
postgres pg_ctl -D /tmp/atom-standby -m fast -w stop
cleanup
trap - EXIT
if docker inspect "$container" >/dev/null 2>&1; then exit 1; fi

mkdir -p "$RUNNER_TEMP/atom-pg-standby-proof"
jq -n --arg source "$(git rev-parse HEAD)" --arg version "$version" \
    '{source:$source,postgres_version:$version,standby_read_only:true,replay_barrier_reached:true,primary_stopped:true,standby_promoted:true,committed_row_retained:true,rolled_back_row_absent:true,new_write_read_back:true,post_promotion_restart_verified:true,disposable_container_removed:true}' \
    | tee "$RUNNER_TEMP/atom-pg-standby-proof/proof.json"
