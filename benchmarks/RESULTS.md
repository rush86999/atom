# Atom Benchmark Results

> Run the benchmark against a disposable Atom instance with a signed-in test
> account and writable workspace. The workbook and feedback checks create
> test data in that instance.

## How to reproduce

Start the full app against a disposable database and Office data directory.
Set `ATOM_USER` and `ATOM_PASS` for a test account from that instance. Install
`httpx` and `openpyxl` in the Python environment used to run the benchmark.

```bash
python benchmarks/run_benchmarks.py \
    --url http://127.0.0.1:8001 \
    --skip-chat --strict --format json
```

Remove `--skip-chat` only for an authorized model benchmark. Pass `--write`
to replace this file with a local run report.

## What is measured

| Benchmark | Category | What it tests |
|---|---|---|
| `health_check` | latency | `GET /health` round-trip (liveness) |
| `routing_stats_responsive` | routing | `GET /api/chat/routing-stats` responds quickly |
| `feedback_loop_writes` | routing | `POST /api/chat/feedback` accepts feedback (correctness) |
| `formula_eval_correctness` | formula | `=SUM(A1:A2)` over `100` + `200` returns `300` (workbook runtime) |
| `canvas_crud_round_trip` | canvas | create → read → update → read → delete and verify absence |
| `canvas_list` | canvas | `GET /api/canvas/` listing latency |
| `chat_round_trip` | latency | end-to-end chat (provider-dependent, no target) |

## Targets

Targets are conservative defaults for a single-node dev instance. Set deployment targets for the workload and environment you need to support.

| Benchmark | Target (P50) | Rationale |
|---|---|---|
| `health_check` | ≤ 50 ms | liveness probes must be instant |
| `routing_stats_responsive` | ≤ 500 ms | dashboard query |
| `formula_eval_correctness` | ≤ 2000 ms | workbook runtime (LibreOffice → formulas → openpyxl) |
| `canvas_crud_round_trip` | ≤ 1000 ms | full CRUD cycle |
| `canvas_list` | ≤ 200 ms | paginated list |
| `chat_round_trip` | — | dominated by upstream LLM latency; reported, not gated |

## Methodology

- Each latency benchmark runs N iterations; **P50 (median)** and **P95** are reported.
- `chat_round_trip` has no target because it is dominated by the upstream LLM
  provider's latency, which Atom does not control. It is reported for trend
  tracking across runs.
- `formula_eval_correctness` is a correctness check (not just latency): it
  verifies the workbook runtime evaluates `=SUM(A1:A2)` to `300`, not just
  stores the formula string. This exercises the LibreOffice → formulas-lib →
  openpyxl fallback chain.
- `canvas_crud_round_trip` times a full create→read→update→read→delete cycle
  against the CanvasAudit-backed CRUD API.
- `feedback_loop_writes` confirms the learning-router feedback path accepts
  input (the training itself happens asynchronously).

## Reference results

Run `python benchmarks/run_benchmarks.py --write` to populate this section
with measured data from your instance.

| Benchmark | P50 (ms) | P95 (ms) | Result |
|---|---:|---:|:---:|
| `health_check` | — | — | — |
| `routing_stats_responsive` | — | — | — |
| `feedback_loop_writes` | — | — | — |
| `formula_eval_correctness` | — | — | — |
| `canvas_crud_round_trip` | — | — | — |
| `canvas_list` | — | — | — |
| `chat_round_trip` | — | — | — |

## CI integration

```bash
# Fail the build if any gated target is missed:
python benchmarks/run_benchmarks.py --skip-chat --strict --format json
```

The `--strict` flag exits with code 2 for a failed check or missed target.
`--format json` emits machine-readable output for CI dashboards.
