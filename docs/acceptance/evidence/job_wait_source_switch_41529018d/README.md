# Original-job switch source-picker repair

Source `41529018d` resets source list, selection, loading, errors and picker state whenever the shared panel changes job generation. Losing credential/source reads remain ignored. The new mounted job-switch control failed at `76468ad12` (disabled picker), then passed with this repair.

Combined selection: 216 passed across 10 suites, including canonical panel/auth, canvas intent/panel/page and Agents-page consumers. TypeScript exit 0. The prior credential negative and 50/165 selections remain recorded in `../job_wait_session_76468ad12/` at their own source checkpoint.

Seven new session controls now cover cookie-only job/source/answer requests, missing credentials, unmount during read/answer lookup and a mounted job switch. A real browser paused-answer proof remains open. No whole-app, day-scale, provider quality, real-account login or multiworker qualification is claimed. Parent runtime PR #1099 is unchanged; this is the web successor PR #1100.
