# Scoped agent catalog under loopback HTTP load

[PR #1216](https://github.com/rush86999/atom/pull/1216) selects the fields used
by the catalog response. This follow-up runs the real route through Uvicorn
and compares the same workload on `c5c59390d` and `598bd2b18`. The local
SQLite fixture contains 100 visible agents, a peer-workspace control, and a
64 KiB synthetic configuration on each row.

Two trials per source ran in baseline, candidate, candidate, baseline order.
All 1,152 measured responses had exactly the expected visible IDs and fields.
At eight concurrent clients, the baseline returned about 85 requests per
second with 103–105 ms p95 latency. The candidate returned 208–217 requests
per second with 42–48 ms p95 latency. See [per-trial results](proof.json).

Run [the probe](test_heavy_http.py) from the pinned source's backend directory.
Use a separate scratch directory for each trial:

```sh
scratch=$(mktemp -d)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 TESTING=1 HF_HUB_OFFLINE=1 PYTHONPATH=. \
  DATABASE_URL="sqlite:///$scratch/import.db" ATOM_LOAD_PROOF="$scratch/proof.json" \
  python3.11 -m pytest -c /dev/null --noconftest -p no:cacheprovider \
  --basetemp "$scratch/pytest" "$PROBE/test_heavy_http.py" -q
```

The fixture substitutes the authenticated principal and runs one app worker
on loopback. These measurements apply to this configuration-heavy workload.
Browser load, real authentication cost, PostgreSQL and deployment capacity
remain outside this result.
