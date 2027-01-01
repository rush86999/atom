# GitHub Actions reference

Source cut: `167c995699cce6b303518fd3be15957b9bb16136`. This reference describes
checked-in workflow definitions, not a report that every run or every app goal
has passed. Recheck the YAML and exact commit's
[Actions](https://github.com/rush86999/atom/actions) when the implementation
changes. The workflow directory contains this README and 19 workflow
definitions: the three principal workflows ([`ci.yml`](ci.yml),
[`docker.yml`](docker.yml) and [`mobile-ci.yml`](mobile-ci.yml)) and 16 focused
probe workflows.

## Triggers and scope

The three principal workflows have these triggers at this source cut:

- `ci.yml` runs on pushes to `main`, pull requests targeting `main` and manual
  `workflow_dispatch`.
- `docker.yml` runs on pushes to `main` and pull requests targeting `main`; it
  does not define manual dispatch.
- `mobile-ci.yml` runs on pushes to `main` and pull requests targeting `main`
  whose changed paths match `mobile/**`, `frontend-nextjs/shared/**`,
  `frontend-nextjs/src/types/api-generated.ts` or
  `.github/workflows/mobile-ci.yml`; it does not define manual dispatch.

The 16 focused probe workflows are scoped by manual dispatch, named
`codex/...` branches or path-filtered pull requests targeting `main`; see the
[probe table](#focused-probe-workflows). No workflow in this inventory defines a
schedule, and there is no current `deploy.yml` or `lancedb-integration.yml` here.

Workflow definitions, acceptance and deployment are distinct. None of these 19
workflows deploys Atom, and building an image, booting a scratch application or
merging a PR is not deployment or proof of production readiness. A workflow
definition or green check is not by itself an acceptance result; acceptance
claims still require the exact head and individual run/case results described
under [Review and operation](#review-and-operation).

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
  balanced["backend-core-balanced"]
  extra["backend-core-extra"]
  extramiddle["backend-core-extra-middle"]
  extraisolated["backend-core-extra-isolated"]
  extratail["backend-core-extra-tail"]
  oracle["backend-oracle"]
  docker["backend-docker"]
  backend["backend-tests"]
  journey["e2e-journey"]
  frontend["frontend-typecheck"]
  install --> quick
  core --> backend
  coreisolated --> backend
  balanced --> backend
  extra --> backend
  extramiddle --> backend
  extraisolated --> backend
  extratail --> backend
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
| `backend-core-balanced` | Focused controls for qualified models, workflow events, reviewed lesson corrections, never-autonomous task baskets and Canvas authority. |
| `backend-core-extra` | The first backend extra lane. Its current test selections are listed in `ci.yml`. |
| `backend-core-extra-middle` | Canvas Office export and shared email draft controls, plus controlled coordination checks. |
| `backend-core-extra-isolated` | Extra tests with isolated state. See the named steps in `ci.yml` for current coverage. |
| `backend-core-extra-tail` | Additional isolated controls, including specialist collaboration authority. |
| `backend-oracle` | Explicit oracle/governance/consumer boundary selections in the YAML. This does not close whole-app ORACLE coverage. |
| `backend-docker` | Hosted real-Docker acceptance for reviewed executable skills: the focused unit test plus the full-service service-restart journey. The container path has no host fallback, `ATOM_REQUIRE_DOCKER_SANDBOX=1` makes an unavailable daemon fail, and the step fails closed unless the emitted receipt proves a real `skill_*` container and a durable receipt re-read after the service restart. |
| `backend-tests` | Aggregate all nine backend lanes shown above. Explicit result checks require every lane to succeed. |
| `e2e-journey` | Boot the backend and frontend and run the selected API/browser journeys. See the gating distinctions below. |
| `frontend-typecheck` | Install frontend dependencies, attempt the web type check, and run the named frontend regression tests plus the menu bar companion install, strict TypeScript/Vite build and Jest controls. The web type-check step itself is currently best-effort; the companion build is gating. |

### Historical backend lane split performance

**Historical:** the measurements and estimates below describe the backend lane
split when it was introduced; they are not current measured timings or a claim
about current runs.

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
- `backend-tests` is green only when every one of the nine backend lanes returns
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

## Mobile CI

`mobile-ci.yml` defines one job, `mobile-ci`, on `ubuntu-latest`. It runs for
the path-filtered main pushes and pull requests listed above. The job uses Node
20 with a locked dependency install, runs strict TypeScript checks and Jest, and
uploads the Jest artifact with 14-day retention. It does not compile native
mobile apps, so a run is not native-app build or release evidence.

## Focused probe workflows

The workflow filenames in the table are under `.github/workflows/`. In the table,
`dispatch` means `workflow_dispatch`; `PR path filter` means `pull_request`
targeting `main` with the workflow's YAML `paths` filter (it runs only when a
changed path matches that list). Named branch pushes are exact branch filters,
not `main` CI. These focused workflows are diagnostics, measurements, contracts
or qualification probes; they do not deploy Atom, and their presence or a green
check does not establish app acceptance.

| Workflow | YAML name | Triggers | Jobs |
| --- | --- | --- | --- |
| `assignment-launch-retry-probe.yml` | Assignment original-launch repair diagnostic | push to `codex/assignment-launch-original-repair-20261202` | `public-api-baseline`, `guided-browser-contract`, `guided-served-browser` |
| `assignment-question-recipient.yml` | Assignment question recipient contract | dispatch; push to `codex/assignment-question-recipient-20261203` | `assignment-question-recipient`, `assignment-inbox-link`, `assignment-recipient-served-browser` |
| `autodev-tool-error-scope-probe.yml` | Auto-Dev tool error scope probe | dispatch; push to `codex/autodev-tool-error-scope-probe-20261203` or `codex/autodev-tool-error-scope-repair-20261203` | `public-read-isolation` |
| `canonical-test-collection.yml` | Canonical backend collection measurement | dispatch only | `collect-documented-suite` |
| `compose-persistence.yml` | Compose persistence | dispatch; PR path filter (15 paths) | `compose-persistence` |
| `custom-component-postgres-upgrade.yml` | Custom Components PostgreSQL upgrade | PR path filter (3 paths) | `component-postgres-upgrade` |
| `document-empty-unit-repair.yml` | Native extraction empty-unit repair comparison | dispatch; push to `codex/document-empty-unit-repair-20261202` | `native-extraction-baseline-and-candidate` |
| `document-pdf-fallback-probe.yml` | Real PDF document fallback boundary diagnostic | dispatch; push to `codex/document-pdf-fallback-20261202` | `real-pdf-public-producer` |
| `employee-initial-information-probe.yml` | Employee initial-information durability diagnostic | dispatch; push to `codex/employee-initial-information-repair-20261202` | `original-intent-public-api`, `initial-question-panel`, `initial-information-served-browser`, `initial-information-affected` (`needs: original-intent-public-api`) |
| `employee-objective-original-repair.yml` | Employee objective original-launch repair diagnostic | push to `codex/employee-objective-original-repair-20261202` | `original-intent-public-api`, `employee-browser-state`, `employee-served-browser` |
| `governance-decision-measurement.yml` | Admitted governance decision measurement pilot | dispatch; push to `codex/governance-decision-measurement-20261203` | `declared-synthetic-measurement` |
| `learning-keyboard-browser.yml` | Learning keyboard browser qualification | dispatch; push to `codex/learning-keyboard-correction-20261203` | `learning-keyboard-browser` |
| `never-rule-delete-probe.yml` | Never-autonomous rule deletion repair diagnostic | dispatch; push to `codex/never-rule-delete-probe-20261202` | `independent-delete-race`, `panel-regression` |
| `postgres-budget-settlement.yml` | PostgreSQL budget settlement | PR path filter (10 paths) | `budget-settlement-postgres` |
| `postgres-current-restore.yml` | Current-schema PostgreSQL logical restore diagnostic | dispatch with `recovery_scope` choice (`sql`, `office`, `vector`, `pitr`, `failback`; default `sql`); push to four named `codex/...` branches with path filter | `current-schema-logical-restore` |
| `postgres-invoice-reservation.yml` | PostgreSQL invoice reservation | PR path filter (3 paths) | `invoice-reservation-race` |

## Review and operation

Use the current PR's exact head and individual check/case results. Earlier-head
success is historical evidence and does not certify a new head. Check-run names
can include expanded matrix labels as well as the job IDs above and in the
probe table. For a focused probe or `mobile-ci.yml`, use its workflow file name
where the example below uses `ci.yml`.

Repository branch protection, code-owner reviews, external security scanners and
administrator permissions are configured outside these 19 workflow definitions.
Their requirements must be read from the current repository/PR state; this
document neither configures nor waives them. Do not invent an approval, hide a
failing case or weaken a gate to make a reference diagram appear correct.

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
