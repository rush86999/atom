# GitHub Actions reference

Source cut: `9b98ff9528d8` (2026-11-09). This reference describes checked-in
workflow definitions, not a report that every run or every app goal has passed.
Recheck the YAML and exact commit's [Actions](https://github.com/rush86999/atom/actions)
when the implementation changes. The workflow directory contains this README,
[`ci.yml`](ci.yml) and [`docker.yml`](docker.yml).

## Triggers and scope

Both workflows run on pushes to `main` and pull requests targeting `main`.
Neither defines a schedule, manual workflow dispatch or deployment job at this
source cut. There is no current `deploy.yml` or `lancedb-integration.yml` here.
Building an image, booting a scratch application or merging a PR does not deploy
Atom or establish production readiness.

## CI jobs and dependencies

The diagram shows job dependencies (`needs`), not an enforced execution order
between independent jobs. Runner capacity can delay any independent job.

```mermaid
flowchart TB
  syntax["syntax-gate"]
  boot["full-app-boots"]
  install["quickstart-install: Python 3.11 / 3.12 / 3.13"]
  quick["quickstart"]
  core["backend-core: shared-DB S1/S2"]
  coreisolated["backend-core-isolated"]
  extra["backend-core-extra"]
  extraisolated["backend-core-extra-isolated"]
  oracle["backend-oracle"]
  docker["backend-docker"]
  backend["backend-tests"]
  journey["e2e-journey"]
  frontend["frontend-typecheck"]
  install --> quick
  core --> backend
  coreisolated --> backend
  extra --> backend
  extraisolated --> backend
  oracle --> backend
  docker --> backend
```

| Job ID | Actual responsibility |
| --- | --- |
| `syntax-gate` | Compile shipped backend modules under Python 3.11, with the archived/environment exclusions in YAML, then run the source-bound documentation inventory boundary controls. |
| `full-app-boots` | Install backend requirements, import the full app, start it and probe `/alive`. This is a boot check, not a business-task completion test. |
| `quickstart-install` | Fresh `make setup`, storage binary compatibility, setup artifacts and app boot for Python 3.11, 3.12 and 3.13 with Node 20. `fail-fast: false` keeps other matrix entries running after a failure. |
| `quickstart` | Aggregate all install entries; `always()` runs the result check and explicitly refuses a non-success matrix result. |
| `backend-core` | The shared-resource cohort: every `sqlite:///test_ci.db` step (S1), every step with no explicit `DATABASE_URL` that resolves to `backend/test_integration.db` (S2), the lane-preservation contract and the remaining un-isolated controls listed in the YAML. It does not run or certify every repository test. |
| `backend-core-isolated` | The T/U-class core steps that declare their own absolute `runner.temp` state or a unique scratch database filename. `MINI-03` and its real-process record restart stay adjacent here. |
| `backend-core-extra` | First contiguous shard of the original extra-lane order (15 steps, ending at the shared email-draft controls). |
| `backend-core-extra-isolated` | Remaining 29 contiguous extra-lane steps, ending with the whole-file generic approved-material consumption controls and the owner-scoped audit evidence and correction controls. |
| `backend-oracle` | Explicit oracle/governance/consumer boundary selections in the YAML. This does not close whole-app ORACLE coverage. |
| `backend-docker` | Hosted real-Docker acceptance for reviewed executable skills: the focused unit test plus the full-service service-restart journey. The container path has no host fallback, `ATOM_REQUIRE_DOCKER_SANDBOX=1` makes an unavailable daemon fail, and the step fails closed unless the emitted receipt proves a real `skill_*` container and a durable receipt re-read after the service restart. |
| `backend-tests` | Aggregate all six backend lanes (`backend-core`, `backend-core-isolated`, `backend-core-extra`, `backend-core-extra-isolated`, `backend-oracle`, `backend-docker`); `always()` plus explicit result checks require every lane to succeed. |
| `e2e-journey` | Boot the backend and frontend and run the selected API/browser journeys. See the gating distinctions below. |
| `frontend-typecheck` | Install frontend dependencies, attempt the web type check, and run the named frontend regression tests plus the menu bar companion install, strict TypeScript/Vite build and Jest controls. The web type-check step itself is currently best-effort; the companion build is gating. |

### Backend lane split performance

The split moves whole step dictionaries; it does not edit, merge, split or
deselect any command, environment variable, timeout or process boundary. The
immutable fixtures (`ci_backend_before_parallel.json`,
`ci_backend_additions.json`, `ci_backend_docker_lane.json`,
`ci_backend_core_extra.json`) remain the coverage evidence, and
`ci_backend_layout_v2.json` models the current placement only.

- Measured baseline: `backend-core` = 72.0 min and `backend-core-extra` = 67.8
  min from the step-row sum in run `44107629339` (that artifact predates the
  M3 step). These were already serial chains inside one job each.
- Estimated largest backend lane after this split: **≈42.6 min**
  (`backend-core`, 2,391 measured step-seconds + a ~165 s setup/install
  allowance). Estimated `backend-core-isolated` ≈32.1 min,
  `backend-core-extra` ≈36.3 min, `backend-core-extra-isolated` ≈34.4 min.
- Estimated cost: two extra setup/install jobs, ≈+5.7 runner-minutes across
  `backend-core` + `backend-core-extra` (139.8 → 145.5 min). No new runner SKU,
  service, action or billing surface.
- These are arithmetic estimates from step-second sums, **not measured wall
  clocks**. Queueing, runner capacity, cache misses and post-job steps are not
  included. `backend-core-extra-isolated` includes the unmetered M3,
  served chat actor-scope and owner-scoped audit steps, so its estimate is a
  lower bound. If any measures large, rebalance the suffix rather than changing
  a command.
- Deployments with a simultaneous-job limit below the new peak will queue and
  invalidate the estimates. The S1/S2 cohorts are deliberately not split; a
  further reduction requires cold-start evidence and a written
  `split_justification` in the layout fixture.

### What a green job means

- The frontend type-check step has `continue-on-error: true`; its job can be green
  despite type errors. The subsequent named regression steps remain gating.
- The API/role/permission journey selection is gating. The UI journey step has
  `continue-on-error: true`; its role-UI command also converts failure to a warning.
  A green journey job alone therefore does not prove all UI cases passed. Inspect
  the case results and logs before making a browser acceptance claim.
- The journey workflow prints server log tails and uploads available screenshots
  with `always()`. Missing screenshots do not imply successful browser coverage.
- Backend tests and app boots use runner-owned scratch database paths specified
  in the YAML. Do not point reproduction scripts at a developer or production DB.
- `backend-tests` is green only when every one of the six backend lanes returns
  `success`. `always()` keeps the aggregate running after a failure, and the
  explicit result checks refuse `failure`, `cancelled`, `skipped` and an empty
  result. A shard that never starts keeps the aggregate pending rather than
  green.
- No fixed duration, universal pass-rate/coverage threshold, full-provider
  comparison or full-app qualification follows from these workflow definitions.

## Docker workflow

`docker.yml` has one independent job, `docker-build`. Its steps run in order:

```mermaid
flowchart LR
  checkout["Check out source"] --> profiles["Validate Compose profile contracts"]
  profiles --> buildx["Set up Buildx"]
  buildx --> image["Build and load atom:test; push=false"]
  image --> smoke["Start runner-local container; check backend /alive and frontend /"]
  smoke --> profile["Compare direct and proxied product profiles"]
  profile --> logs["Print log tail"]
  smoke -. On shell exit .-> cleanup["Remove smoke container"]
```

The image is loaded locally for the smoke test, not pushed to a registry. The
smoke step uses a scratch SQLite database and test-only configuration. Its final
assertions require responses from both app endpoints and matching product
profiles through the direct backend and frontend proxy. After the container
starts, the shell installs an exit trap to remove it, including when a later
assertion fails. The log tail runs after the assertions succeed.
There are no staging/production environments, canary rollout or automatic rollback
steps in this workflow. Do not use its success as deployment evidence.

## Review and operation

Use the current PR's exact head and individual check/case results. Earlier-head
success is historical evidence and does not certify a new head. Check-run names
can include expanded matrix labels as well as the job IDs above.

Repository branch protection, code-owner reviews, external security scanners and
administrator permissions are configured outside these two YAML files. Their
requirements must be read from the current repository/PR state; this document
neither configures nor waives them. Do not invent an approval, hide a failing case
or weaken a gate to make a reference diagram appear correct.

Useful read-only GitHub CLI commands (run in a checkout of this repository):

```bash
gh run list --workflow=ci.yml --limit 10
gh run view RUN_ID
gh pr checks PR_NUMBER
```

Use the actual run/PR number. Re-running, cancelling, approving or merging is a
separate authorized action, not part of reading a workflow reference.

For local commands and prerequisites, start with the repository
[README](../../README.md). Diagram rendering and source-semantic review are
separate checks; a valid SVG alone does not prove the jobs or dependencies match.
