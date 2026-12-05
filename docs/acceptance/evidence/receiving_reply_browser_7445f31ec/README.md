# Receiving reply and independent quote through the served UI

Two focused tests passed on [PR #1206](https://github.com/rush86999/atom/pull/1206)
at `7445f31ec` with Python 3.11. While the original assignment waited for
receiving evidence on purchase order `PO-8841`, its independent quote
completed at 105.00. After the receiving record was attached, the browser
displayed the exact purchase order and sent the quantity `2` through the
normal correlated response form.

The original wait closed and remained closed after reload. Reconciliation
returned 270.00 on the same run. The previously completed quote and source
read retained their operation IDs. An identical delivery left exactly one
reconciliation step. The companion API test exercises wrong correlation,
wrong party and wrong answer type refusal.

Apply [the browser test overlay](browser-probe.patch) with
`git apply --unidiff-zero` in a fresh checkout with installed frontend
dependencies. Run `tests/test_employee_durable_wait_g5.py` with
`-k 'independent_work_and_exact_reply or wrong_correlation'` from the backend.
The browser runs against a served application with fixture identity,
controlled model output and synthetic records. Live receiving systems,
provider delivery, and real elapsed waits remain separate verification.
