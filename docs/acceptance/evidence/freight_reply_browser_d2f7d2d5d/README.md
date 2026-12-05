# Freight clarification through the served assignment UI

Two tests passed at [PR #1196](https://github.com/rush86999/atom/pull/1196)
source `d2f7d2d5d` with Python 3.11. The public task route opened an original
freight question and held the calculation. A malformed answer, the wrong
currency, and a peer's answer did not consume it.

In the browser case, the owner entered `0 USD` through the normal assignment
form. The reply closed the original question and reload kept it resolved.
Durable calculation readback returned 106.25 and cited that question as
the freight source. A matching replay did not calculate again; changing
the answer was refused. The companion API case accepted `11.40 USD` and
returned 120.50.

Apply the [test-only overlay](browser-probe.patch) with
`git apply --unidiff-zero` in a fresh checkout. Use installed frontend
dependencies and run `tests/test_assignment_routes.py` from the backend with
`-k quote_waits_for_owner_freight_and_resumes_original`. The browser uses a
fixture session with served frontend and API processes, and the tests use
controlled model output and SQLite. No live vendor, mailbox, model, or spend
is covered.
