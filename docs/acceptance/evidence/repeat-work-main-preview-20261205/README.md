# Repeat-work merge preview

PR #1213 head `24ab9ccb67933f2519df8611f38138449578c25e` combines cleanly with main `6ae2e2990cbb766ba1b2af8340bbc4daeeb1c38c`. Preview tree: `ec318d2c1b5c46a7872df83d5210804302e0638e`.

Python 3.11 ran `test_graduation_route_runtime.py`, `test_employee_durable_wait_g5.py`, and `test_assignment_routes.py` using `-k 'route_marker or graduation or route_selection or repeat or durable_wait'`. Result: 79 passed, 83 deselected. Both route-marker cases passed, including the concurrent peer edit that must stop advancement.

Directly combining #1209 with #1213 reports overlapping edits in the assignment route and matching test. #1213 contains its own post-marker read and expands the marker test with a concurrent change. If #1209 lands first, reconcile those two files against the actual new main, preserve the #1205 stale-evidence tests, and verify the resulting tree before merging #1213. Hosted checks and live graduation qualification remain separate.
