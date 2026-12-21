# dec21-revised-synthetic-two-domain-v1

This public regression checks workbook retrieval, quote calculation and invoice reconciliation. The inputs are known in advance. Keep the November 2 held-out benchmark unavailable until its exact workbook is recovered. Never use these results for that benchmark or for model graduation.

Run from backend with an isolated test database.

```sh
TESTING=1 PYTHON_DOTENV_DISABLED=1 python -m pytest --asyncio-mode=auto -q tests/test_revised_synthetic_two_domain.py
```

## Expected and observed on the corrected reader

The [published workbook](evidence/employee_g5_integrated_change_62fa207647/price-book-v2.xlsx) has SHA-256 `71c051d67a9524135109230f265b8761da4e0fb75a9770ac44f8e21cd68d884f`. Before the correction, only Z999 survived extraction and coverage appeared complete. Now Prices!A2 and A3 identify A and B, and Z999 is absent.

The test supplies selling prices per individual unit, a pack size of one, no discount, no tax and USD 7.50 freight as synthetic terms. The workbook supplies quantities, prices and currency. Two at USD 120 and three at USD 55 give USD 405.00 before freight and **USD 412.50** total.

The invoice test reuses facts from the [public assignment](evidence/employee_g5_heldout_recovery_8995f433d/durable-assignment.json). INV-4491 and the receipt agree on three units against PO-7302. Three at USD 42.50 plus USD 12.75 freight give **USD 140.25**.

Both calculations passed in isolation. A separate workflow run still needs to demonstrate waiting for the receipt, completing the quote while waiting, resuming after restart and producing a review document. No live provider or Brennan data is involved.
