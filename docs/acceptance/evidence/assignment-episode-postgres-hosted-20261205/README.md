# Hosted PostgreSQL assignment episode verification

[GitHub Actions run 47497553908](https://github.com/rush86999/atom/actions/runs/47497553908) passed all three separate jobs on PostgreSQL 16.16. The JSON files are the original downloaded job receipts.

| Case | Job | Result |
| --- | --- | --- |
| Replay | 145603973481 | One episode linked to the original assignment run and its exact scope after replay |
| Simultaneous | 145603973796 | Both workers returned 200. A separate application process read back one run and one verified scoped episode |
| Precommit exit | 145603973837 | Abrupt exit after episode flush left neither a terminal run nor an episode. A fresh process recovered one scoped episode and preserved both original operations |

Executed source: `6a9bea10d57bb66f7c68a8295872b2d97f5141ed`. Compared with PR #1210 at `e4765ea30`, the only backend differences are `backend/tests/test_assignment_launch_receipt_contract.py` and `backend/tests/test_assignment_routes.py`. Backend runtime content is identical between the two commits. The diagnostic workflow and runners live on the diagnostic branch.

These jobs qualify the tested replay, worker overlap and precommit crash cases. Production soak and autonomy qualification remain open. The replay report explicitly records that constitutional adherence and efficiency were unmeasured.
