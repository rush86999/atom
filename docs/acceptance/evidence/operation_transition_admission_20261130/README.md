# Original operation admission ordering

Source `865dfbaaa` extends the existing operation ledger with optional synchronous source/authority admission before status DML and a server-owned namespace override for staged non-execution work. The existing winner-only effect remains after CAS. No caller-write tracking is bypassed; stale initial material does not invoke admission, later peer winners preserve their receipt, and refusal rolls back local claims/status/effect. Old callers keep their path and default namespace.

Thirty real SQLite admission/effect/source-allocation controls pass on both interpreters. This qualifies the primitive only: the correction runner is not integrated, and its two unrepaired negative controls remain open. No provider/model, actual account, migration, new runner, deployment, PostgreSQL or whole-app completion claim.
