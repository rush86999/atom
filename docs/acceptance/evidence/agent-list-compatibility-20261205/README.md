# Agent list projection compatibility

PR #1216 head `598bd2b18` combined cleanly with main `a98ed64f`, yielding tree `8a1fc6cd6dc7093d5cba6061e90d39607faa3753`. The route file was identical in the PR and the merge preview.

Python 3.11 passed 22 tests across `tests/api/test_agent_routes.py`, `tests/api/test_agent_routes_coverage_ext.py`, `tests/unit/api/test_agent_routes.py`, and `tests/test_agent_routes_coverage.py` with `-k 'list or category or recent'`. This is bounded compatibility coverage for the scoped projection, separate from the earlier synthetic throughput measurement and any production capacity claim.
