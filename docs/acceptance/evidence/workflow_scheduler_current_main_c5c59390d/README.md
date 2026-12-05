# Scheduled workflow recovery on current main

Twenty-four tests passed on `c5c59390d` with Python 3.11. The process restart
case scheduled a durable job and shut down the original scheduler before
the run time. A separate process fired the same job and paused its first
step for approval with zero dispatches. After the authorized public decision,
the original execution produced one result and one matching durable receipt.
A second scheduler process did not fire it again.

The other selected cases cover caller scope, rejected and changed approval
material, cancellation, and paused, cancelled, or previously fired jobs after
restart. This is SQLite jobstore and execution evidence for the selected
workflow paths. It uses controlled work and does not qualify live models,
PostgreSQL scheduler failover, or production multi-worker behavior.

Run from the backend directory at the pinned source:

```sh
scratch=$(mktemp -d)
TESTING=1 HF_HUB_OFFLINE=1 DATABASE_URL="sqlite:///$scratch/import.db" \
  python3.11 -m pytest -p no:rerunfailures -p no:randomly \
  -p tests.controlled_network_guard -q -o log_cli=false -o addopts='' \
  --basetemp "$scratch/pytest" tests/test_workflow_scheduled_process_restart.py \
  tests/test_workflow_public_approval_flow.py tests/test_workflow_scheduler_recovery.py \
  tests/test_workflow_approval_scope.py
```
