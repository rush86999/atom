# Backend lane timing review

Compared [the exact parent run](https://github.com/rush86999/atom/actions/runs/47372900147)
with [the candidate run](https://github.com/rush86999/atom/actions/runs/47375372553)
for [PR #1179](https://github.com/rush86999/atom/pull/1179).

The longest complete backend lane increased from 69.15 to 80.78 minutes.
Across the four rebalanced lanes, execution rose from 238.70 to 283.65
runner-minutes. Both comparisons exclude queue time.

The [placement preview](placement-preview.json) follows 118 successful
`Run ` steps with unique matching names. It excludes duplicated setup names.
Moving the six steps while holding the parent's measured step times constant
would reduce the longest matched-step sum from 3,961 to 3,674 seconds. That
is a placement estimate. On the candidate, the longest matched-step sum was
4,655 seconds. Steps that stayed on the same lane also slowed, including
automatic source-answer continuation (536 to 994 seconds) and the main
backend selection (702 to 1,088 seconds).

Keep #1179 in draft. A fresh speed claim needs repeated hosted measurements
that compare both overall lane duration and runner-minutes. The present merge
queue also has a separate runner backlog, which elapsed step timings exclude.
