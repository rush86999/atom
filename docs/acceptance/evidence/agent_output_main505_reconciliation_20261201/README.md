Main reconciliation after Canvas handoff merge

PR1095 merged as505dc9e75, byte-identical to reviewed head a2cab462b; all17 checks passed. PR1096 output runtime and its14+expanded-scope controls remain byte-identical to previously qualified55369b53a/5ac21f69d. Only the additive CI catalogue conflicted; resolution preserves the handoff gate and the separate output-recovery row.

The full CI preservation contract passed692 controls in a fresh temporary root, with no source drift. Initial attempt retained691 passing plus one pytest numbered-directory setup error; it is not reported as a passing run. Its original log/JUnit/world remains local. The fresh complete gate validates both catalogue and workflow additions; no tests removed or skipped. The initial runner preparation aborted before tests because its copied source list named coordination-only files; corrected before either gate.

This merge requires fresh exact-head hosted checks. No inherited green, model-quality, deployment or whole-app completion claim.
