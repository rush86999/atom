# Combined procurement verification

On December 5, 2026, Python 3.11 ran 77 controlled tests on source `2f7da7512`. All passed. The checkout combines the quote and receiving continuation with native assignment history, verified downloads, and stock-invoice owner selection.

From the backend directory in that checkout, run:

```sh
python3.11 -m pytest -p no:rerunfailures -p no:randomly -q \
  -o log_cli=false -o addopts='' \
  tests/test_employee_durable_wait_g5.py \
  tests/test_employee_work_requests.py \
  tests/test_employee_compact_adaptation.py \
  tests/test_employee_source_selection_contract.py \
  tests/test_stock_invoice_launch_attachment.py \
  tests/test_stock_invoice_launch_process_recovery.py \
  tests/test_stock_invoice_launch_store.py
```

The first invocation, with the local pytest-randomly plugin enabled, reported 5 passes and 142 setup or teardown errors from the plugin's seed handling. The corrected invocation disabled that plugin. The test selection and source were the same.

The suite exercises controlled quote calculation, typed receiving evidence, independent steps during a wait, and review, replay, and process recovery for stock-invoice launch. The result covers the combined source in the selected tests. Full browser integration, actual provider and vendor operations, and production rollout remain separate qualifications.

## Browser qualification

A separate scratch checkout at the same source applied only the recorded
[quote browser test overlay](quote-browser-probe.patch). Apply it with `git apply --unidiff-zero`, then run the same pytest
options with `tests/test_assignment_routes.py -k
'reviewed_quote_binds_confirmed_supplier_price and True'`. Two selected
tests passed, with 86 deselected. One selected case exercised the browser
callback below.

The controlled mailbox reply produced a quote for USD 131.25 and a seven
business day lead time. Chromium opened its assignment through a served
Next.js frontend and downloaded the DOCX through Atom's ordinary UI. The
download matched the original artifact byte for byte. Reloading showed
exactly one Download action.

The browser used a synthetic session and the application routes on isolated
loopback services. This adds browser evidence for the quote receipt, with no
live mailbox, provider, or new general browser-integration claim.
