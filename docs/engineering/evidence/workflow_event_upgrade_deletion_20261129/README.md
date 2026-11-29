# Legacy upgrade: exact deletion checkpoint

**Unfinished draft family.** Runtime checkpoint `b4a009f02` adds an internal continuation of persisted upgrade consent. It does not wire native continuation into the public action/worker, create a successor, activate a canonical contract, filter old events at admission, or complete the migration work order. PR1082 remains draft.

The existing operation ledger claims current authority/credentials, exact source material and one destructive dispatch before DELETE. Native account/folder and the full old subscription are verified. A lost response or interrupted dispatch performs exact GET reconciliation only; a still-present target is never deleted again. Native404 absence is distinguished from outages. The separate absence receipt and exact deletion audit commit atomically. Missing/corrupt proof refuses; creation remains a separate untouched claim. The original enrollment is not rewritten.

The shared native result sanitizer from PR1083 is preserved alongside this branch's explicit callback state, lifecycle and immutable-ID API support. Native errors retain a safe class/status and constant message, not arbitrary provider diagnostics. The pre-existing HTTP logging repair and target encoding remain intact.

## Controlled verification

Python3.11; `TESTING=1`; owned scratch SQLite; synthetic credentials; controlled Graph plus owned loopback HTTP:

```text
python3.11 -m pytest -p no:randomly \
  tests/test_workflow_event_upgrade_deletion_contract.py \
  tests/test_workflow_event_source_upgrade_preparation.py \
  tests/test_microsoft365_subscription_target_contract.py \
  tests/test_microsoft365_subscription_create_error_contract.py \
  tests/test_microsoft365_subscription_wire_contract.py \
  tests/test_microsoft365_subscription_error_result_contract.py \
  tests/test_workflow_event_source_enrollment.py -q
```

**57 passed, 8 warnings, 56.53 seconds.** Seven deletion controls cover confirmed absence, lost DELETE response, unknown effect with target still present then later404, provider outage, missing deletion audit, failed receipt/audit transaction followed by reconciliation without another DELETE, and wrong native target material before dispatch. Preparation and existing enrollment controls remain selected.

The existing 12 subscription callers plus source immutable-ID/lifecycle adapter controls also passed: **44 passed, 6 warnings, 21.57 seconds**. Exact commands are retained in `COMMANDS.json`.

No model output supports this result. A requested free-model Go route returned HTTP400 model-not-included. After official Console documentation and local metadata established the correct free route, its single request returned HTTP429 free-usage-limit with an explicit cooldown. No completed review, account rotation, paid fallback or retry campaign occurred. These CLI calls used GitHub-verified public source only and denied tools; they were unrelated to app/provider qualification.

Private negative logs and scratch worlds remain retained. No live Graph/account deletion, provider/model campaign inside the app, deployment, schema migration, queue, runner or new write engine was used. Full creation/callback/GET recovery, receipt bridging, cutoff enforcement, prior pending-work completion, worker/UI/fresh-process qualification and unbound legacy cases remain required by the [work order](../../work_orders/WORKFLOW_EVENT_CONTRACT_UPGRADE_2026_11_28.md).
