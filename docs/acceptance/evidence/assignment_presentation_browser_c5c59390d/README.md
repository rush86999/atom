# Current-main assignment presentation delivery

Two focused tests passed on source `c5c59390d` with Python 3.11. The public
assignment route produced a three-slide eligibility presentation from a
synthetic source and the supplied structure. Chromium opened the original
assignment and downloaded the PPTX. Its bytes matched the generated file,
its slides retained Overview, Findings and Sources, and its source name
and record identifier were present. Reload showed one download action.

The adjacent API case counted three rows in an authorized synthetic workbook
and retained the workbook name in its deck. It displayed the result as a row
count.

Apply the [test-only overlay](browser-probe.patch) using
`git apply --unidiff-zero` on the pinned source. With frontend dependencies
installed, run `tests/test_assignment_routes.py` from the backend with
`-k 'second_domain_presentation or guided_connected_count_presentation'`.

The browser is served against the real application routes with fixture
identity. The deck is a controlled deliverable from authorized local data
and supplied presentation content. This does not qualify model-authored
presentations, prior editing/restart evidence, or live connected sources.
