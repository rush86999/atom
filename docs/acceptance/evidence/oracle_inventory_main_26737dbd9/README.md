# Current-main mutation declaration inventory

Read-only source cut `26737dbd9f4b`, compared with original `0f9796401`.
This does not replace the original canonical inventory or close ORACLE-01.

| Static declaration category | Original | Current cut | Added | Removed |
|---|---:|---:|---:|---:|
| Mutating HTTP decorator declarations |827|860|33|0|
| Existing high-risk name markers |366|379|13|0|
| Provider class write-method names |311|313|2|0|

The unchanged existing scanner (`scanner.py`) read Git archive streams. A separate
strict UTF8/AST pass inspected418baseline and419current Python files, with zero
parse failures. Full row sets and deltas are retained so family selection can
use exact file/handler/method/decorator-path identities rather than stale totals.
No application import, live DB read, route execution, installation or model call
was used. This was a small metadata/AST check, not a local test/build campaign.

These are declarations, not mounted endpoints. Router prefixes, dynamic route
registration, effective dependencies, reachability, authority, actual effects,
receipt semantics and recovery are not verified by this count. A high-risk marker
is a name heuristic; an added declaration is not itself a reproduced defect.

Before choosing a family, reconcile its current implementation and accepted
evidence, parallel HTTP/tool/provider consumers, and authoritative remote PR
state. Preserve already accepted bounded work and reproduce a concrete boundary
gap before proposing a repair. Newly added assignment/Project declarations include
families already carrying bounded evidence; this packet does not reopen them.

Original143claim identities,18canonical goals, historical111/123 result and
`app_complete:false` are unchanged. PostgreSQL/multi-worker/soak and whole-app
ORACLE qualification remain open. No merge or deployment is certified here.

Public JSON is a labeled derivative: full40/64hex source strings are replaced
with12-character prefixes. Original bytes and full source/digest map remain
retained privately. `MANIFEST.json` contains Git blob prefixes; `scanner.py` is
unchanged original source. Historical inventories are not edited or regenerated.
