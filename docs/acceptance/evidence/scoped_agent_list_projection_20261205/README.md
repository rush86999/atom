# Agent catalog SQL projection

The agent list uses only five registry fields. The candidate selects those
fields and keeps the existing visibility filter and scoped last-run query.

The timed workload uses Python 3.11, FastAPI TestClient, isolated SQLite,
100 visible agents and one peer-workspace control. Every registry row has a
64 KiB synthetic configuration value. Each trial has eight warmups and 80
timed reads. Every response is checked for the exact visible IDs and public
fields. The sequential trial ran the candidate first, then the baseline.
The earlier parallel run is retained as a secondary diagnostic.

Reproduce on each source in [the result](proof.json). From that source's
backend directory, use the probe from this evidence packet and a fresh
scratch path:

```sh
scratch=$(mktemp -d)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 TESTING=1 PYTHONPATH=. \
  DATABASE_URL="sqlite:///$scratch/test.db" python3.11 -m pytest \
  -c /dev/null --noconftest -p no:cacheprovider -p pytest_benchmark.plugin \
  -p tests.controlled_network_guard --basetemp "$scratch/pytest" \
  --benchmark-json="$scratch/benchmark.json" "$PROBE/test_projection_workload.py" -q
```

Twelve existing agent-read scope checks also passed on the candidate.
The measurements describe this configuration-heavy local workload only.
