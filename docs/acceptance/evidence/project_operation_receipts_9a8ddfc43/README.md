# Backend project operation receipts and replay

Runtime `9a8ddfc43` passed **68 controls on Python3.11 and3.14 each**, with no failures, errors, skips or source changes. This includes44 prior project/task authority/material regressions and24 operation/outcome controls. The original exact feature probes move from2fail/1pass to3pass.

The optional operation identity now binds the complete request and stable create target. Project CAS and one AuditLog receipt commit together through the existing decision receipt/replay engine. Fresh readback requires both the original target material and current actor/scope. An identical late winner reconciles; changed requests conflict; changed/deleted targets or tampered receipts remain unverified and are never reapplied. No-change updates produce no update receipt. Unrelated financial writers and caller dirty/flushed work are preserved.

Actual mounted-router/scratch-SQL controls cover confirmed IntegrityError rollback (effect none), postcommit readback failure (committed), loss after an actual commit (unknown with original identity/do_not_repeat), successful original-operation recovery (committed with zero additional effects), nullable material and deactivation/scope changes. Authentication resolution, race seams and fault injection are controlled. This is not a normal-token, browser/reload, PostgreSQL/multi-worker, live-business or whole-family acceptance. The ordinary consumer's retained-intent/recovery qualification remains required.

Original probe bytes are tracked as `baseline_probe.py`; its sibling fixture is the existing `backend/tests/test_web_projects_durable_boundary.py` at baseline6f8ab3b072f3, copied to scratch as `retained_existing_tests.py`. Reproduce only with TESTING=1 and an explicit scratch DATABASE_URL; never use a live database. Raw logs, JUnit and original scratch files remain at the JSON paths and have not been rewritten or represented as tracked artifacts. The source manifest uses Git blob prefixes for the declared runtime and these four artifacts, excluding itself.

PR1109 and integrated candidate1107 remain unchanged. All143original claims/18goals remain preserved; app_complete:false.
