# Goal 9 configured-budget regression on main

Source: `c5c59390dae133987f5c80b14c28b4896eb5a1bd`.

Run from the backend directory:

```sh
TESTING=1 PYTHONPATH=. python3.11 -m pytest -p no:rerunfailures -q \
  tests/test_goal9_durable_settlement.py tests/test_goal9_whisper_attempts.py \
  tests/test_budget_caller_transaction_contract.py
```

Result: 57 passed, 5 warnings, 59.59 seconds. The selection exercises durable settlement, Whisper attempt accounting, and caller-transaction isolation. This is a local regression check. Live provider settlement and production PostgreSQL budget verification are outside this result.
