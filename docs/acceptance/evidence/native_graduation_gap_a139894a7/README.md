# Native graduation readiness message

The ordinary readiness route was read with an authenticated admin fixture
and two independent scratch copies of the retained 50-episode qualification
database. SQLite opened the retained source read-only. The retained data came
from the controlled native assignment campaign. The captured score was 88.46
in both runs.

| Source | Verdict | Gaps |
| --- | --- | --- |
| `c5c59390d` | Supervised agent is not ready for Autonomous | Empty |
| `a139894a7` | Supervised agent is not ready for Autonomous | Readiness score 88.46 below required 95.00 |

Both runs returned HTTP 200 with qualification still unresolved. The change
is an actionable explanation at the same target and threshold. This test made
no promotion request.

The [probe](probe.py) takes a retained SQLite URI path, a new local output
database path, and either `main` or `candidate`. Run from the corresponding
source's backend directory with `TESTING=1`, `PYTHONPATH` set to that
directory and an isolated SQLite `DATABASE_URL`.
