# Scoped agent-list loopback baseline

Source: `c5c59390dae133987f5c80b14c28b4896eb5a1bd`. Python 3.11 on macOS, one
Uvicorn process, a synthetic workspace identity and a fresh local SQLite
database. The app fixture includes 100 eligible agents and one peer-workspace
control. Every measured response returned precisely the ten expected
category-filtered IDs. There were eight warmups for each client count, excluded
from the 96 measured requests per count. The concurrent client pool used
the same local HTTP origin and kept connections available for reuse.

The single run had p95 values of 3.96, 13.95 and 33.47 ms at one, four and
eight concurrent clients. The request rate leveled off near 300 per second in
this fixture. The run does not measure deployment capacity, browser load,
authentication cost, multiple app workers, PostgreSQL, or model latency.

Run against the pinned source from its backend directory. Set `PROBE` to the
absolute path of the evidence directory and keep scratch data separate:

```sh
scratch=$(mktemp -d)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 TESTING=1 PYTHONPATH=. \
  DATABASE_URL="sqlite:///$scratch/test.db" ATOM_LOAD_PROOF="$scratch/proof.json" \
  python3.11 -m pytest -c /dev/null --noconftest -p no:cacheprovider \
  -p tests.controlled_network_guard --basetemp "$scratch/pytest" \
  "$PROBE/test_loopback.py" -q --tb=short
```

The server binds only to the loopback interface, and the controlled network
guard blocks nonlocal connections. The probe shuts down its own server and
checks that the thread exits.
