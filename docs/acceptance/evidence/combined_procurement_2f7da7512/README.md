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
