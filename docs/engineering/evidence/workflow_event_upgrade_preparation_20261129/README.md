# Legacy event-contract upgrade: preparation checkpoint

Status: **unfinished draft runtime**, not a completed migration or registered successor. Runtime checkpoint `23e4c32af`; this delivery adds authority-loss and missing-ledger controls. PR1082 remains draft.

The public upgrade request freezes explicit from-now consent, a server-selected cutoff, original encrypted enrollment material, native identity, a private successor plan and separate delete/create operation claims. One source CAS transaction pauses new callbacks. The original enrollment operation and pending workflow execution remain unchanged. Fresh readback proves the preparation; retry cannot allocate replacement claims or repeat native mutation. There is no native deletion, successor creation, automatic continuation or activation in this checkpoint. Its response is HTTP503 `upgrade_prepared`, never `registered`.

## Verification

Python3.11, `TESTING=1`, an owned scratch SQLite database and synthetic test secret:

```text
python3.11 -m pytest -p no:randomly \
  tests/test_workflow_event_source_upgrade_preparation.py \
  tests/test_workflow_event_upgrade_request_contract.py \
  tests/test_workflow_event_source_http.py \
  tests/test_workflow_event_source_registration.py \
  tests/test_workflow_event_source_enrollment.py -q
```

85 passed, 34 warnings, 83.57 seconds. This selection exercises the real public router and production source/operation/audit transactions with controlled Graph/authentication on scratch databases. It is not a live account or full-main qualification.

Preparation negatives cover malformed/missing consent and caller-selected cutoff/scope, foreign native mailbox, failed preparation audit, demotion between native read and SQL claim, and a missing original delete claim. The demotion remains committed while source and ledgers remain unchanged. Missing original claims refuse without provider I/O or reallocation. Original enrollment receipt columns are compared before/after; pending work is retained and callbacks pause.

An initial new authority test expected `SOURCE_AUTHORITY_CHANGED`; the existing current-manager resolver correctly returned HTTP403 `SOURCE_OWNER_UNAVAILABLE`. Only that overly specific test expectation changed. The original negative log remains private; no runtime guard was relaxed. A separate attempted command used a nonexistent neighboring test filename and exited4; the final command above selects the actual public HTTP test file.

The frozen full migration positive in `test_workflow_event_source_upgrade.py` still requires registered native cutover, old-event exclusion over callback/catchup, original pending work plus new work completing once, replay without another mutation, durable receipt bridges, fresh-process/browser qualification and interrupted-stage recovery. None is inferred from preparation. Read the [complete work order](../../work_orders/WORKFLOW_EVENT_CONTRACT_UPGRADE_2026_11_28.md) before continuing.

Raw logs, original negative records and source-bound scratch databases stay private. No live provider/account mutation, deployment, credential action, schema change, new runner, table or queue occurred.
