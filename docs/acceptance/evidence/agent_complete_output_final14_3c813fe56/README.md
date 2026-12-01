# Complete output recovery — final local controls

Fourteen controls pass on Python 3.11 and 3.14. Both ran from working tree
506a2709b plus the exact fixture correction now committed as 3c813fe56;
every captured source byte matches that commit. Transport is blocked.

The retained first 14-case run has 13 passes and one fixture failure: ORM
JSON dirty checking treated True as equal to integer 1, leaving the intended
corruption unwritten. Explicit Core UPDATE repairs the fixture; runtime guards
are unchanged. Original failure SQL/log/JUnit remain private and retained at
/private/tmp/agent-full-output-main14-311-20261201/.

Full output, >20k output, malformed records, terminal failures, legacy incomplete
summaries and stale-output clearing are covered. Existing readback/wait regression,
hosted CI, process restart and broader coordination execution are not certified here.
