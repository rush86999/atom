# Output execution scope review

A tool-disabled DeepSeek Flash review of three anonymously public files identified
two gaps. Root reproduced all six negative twins on runtime352467bde: null scope
acted as a wildcard and the producer updated an execution by id alone.

The existing producer now claims exact agent/workspace/nullable tenant in its
transaction, refreshes the locked row, and refuses zero-match without changing the
peer. Recovery compares nullable scope exactly. Equal-null personal scope remains
valid in internal writer/reader twins; null never grants another scope.

Expanded real API/GenericAgent/SQL output/readback/outcome/wait gate:37 passed on
Python3.11 and Python3.14, with external transport blocked and no source drift.
Final exact-head hosted qualification remains open. No live-model, restart, multi-worker or whole-app claim.

JSON files are terminal extracts. Original failure SQL/log/JUnit remain retained at
/private/tmp/agent-output-scope-negative-352467bde-20261201/. Negative-probe bytes
match the original captured test hash. Current source blobs match the passing run.
Public-only CLI review/provenance is retained at
/private/tmp/atom-agent-cli/output-public-deepseek-review-20261201/. Reported cost0;
no tools or fallback model. Root independently reproduced the findings.
