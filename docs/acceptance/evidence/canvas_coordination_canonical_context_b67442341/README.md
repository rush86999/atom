# Internal canonical coordination and real context — intermediate

Two controlled real GenericAgent/SQL cases pass on3.11: short and long outputs.
Each admits the original task and two canonical AgentJobs, calls the existing
_dispatch_admitted_run/execute_agent_task/GenericAgent path, persists two real
AgentExecutions, and reads complete attributed outputs. Repeated advancement and
readback leave two executions and two reasoning calls. Only reasoning, budget
preflight and unrelated episodic memory are doubled; transport is blocked.

The second reasoning boundary receives the first actual complete output. Both
receive the exact opaque task and frozen Canvas content in the canonical JSON
task input. This is observed at _react_step, not inferred from a context key.
Original task text is preserved as JSON data; no business-domain heuristic.

The first two-case prototype failed because it assumed Job status completed;
canonical jobs use success. Its exact failed service/test bytes match captured
hashes and are retained here; raw SQL/log/JUnit remain private. The repair reuses
canonical outcome vocabulary. A later source/guard commitment check freezes the
same Canvas content that the original source claim binds.

Runs used b67442341 plus captured uncommitted controller/test bytes. Current
source blobs match canonical_context2. The original admission15 gate separately
passes at clean b67442341; no claim that this earlier gate ran the later controller.

NOT submitted/accepted: public route remains unwired and its three negatives
remain open. Dynamic/recruitment semantics, automatic approval/missing-info
continuation, pending/crash recovery, final outcome commitment/peer mutation,
full corrected current gate on3.14, affected regressions and hosted checks remain
required. This is not a guard-only substitute for the complete work order.

Exact executed helper bytes are also retained as executed_service.py: only the
module docstring changed after that run; all implementation AST nodes match7da.
The source-blobs reference resolves to this Git-tracked executed artifact.
