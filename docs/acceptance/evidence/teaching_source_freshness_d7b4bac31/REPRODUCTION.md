# Reproduction, source scope and retained provenance

Use a fresh isolated checkout at MANIFEST.json's executed_source. Python3.11 and3.14 were separate verification interpreters; this does not change the quickstart's supported Python3.11–3.13 policy. Dependencies were already installed. No install or provider/network call is part of the recorded tests.

## Focused controls

From the repository root, use new scratch SQLite/data/Lance/office directories and a synthetic signing key. Set TESTING=1, PYTEST_DISABLE_PLUGIN_AUTOLOAD=1, PYTHONDONTWRITEBYTECODE=1, backend PYTHONPATH, DATABASE_URL, ATOM_DATA_DIR, ATOM_LANCEDB_PATH, LANCEDB_URI and ATOM_OFFICE_DIR. Never point any harness at the development database or an original retained world. The recorded focused command, separately for each interpreter, was:

```bash
python -m pytest -c /dev/null --noconftest -p no:cacheprovider \
  backend/tests/test_shared_lesson_reference_freshness.py \
  backend/tests/test_native_lesson_source_freshness.py \
  backend/tests/test_ci_backend_lane_contract.py::test_every_existing_backend_command_environment_and_setup_is_preserved \
  backend/tests/test_ci_backend_lane_contract.py::test_lineage_ownership_is_single_lane \
  backend/tests/test_ci_backend_lane_contract.py::test_required_backend_check_waits_for_all_lanes_even_on_failure \
  -q --tb=short --basetemp NEW_SCRATCH/worlds --junitxml NEW_SCRATCH/junit.xml
```

NEW_SCRATCH means a new owned absolute path, not literal reuse of another run. Supply the environment above first. Each version passed30controls. Native promotion uses the existing real scratch-JWT/current-user fixture; dataset promotion uses its retained controlled-auth fixture. Do not describe both as ordinary user/browser authentication.

## Broader final-source selection

The actual final-source supervisor ran three independent cohorts per interpreter, retaining the existing backend conftest. Its common flags were `-c /dev/null -p no:cacheprovider -p pytest_asyncio.plugin -vv --durations=20 --tb=short --basetemp NEW_SCRATCH/worlds --junitxml NEW_SCRATCH/junit.xml`, with plugin autoload disabled and the same scratch environment. It did not use `--noconftest`. The public packet's regression JSON records actual totals and selected-baseline comparisons.

Reader cohort: the shared-reference test file; core/test_student_learning_service.py; core/test_generic_agent_worktime_lessons.py; test_lesson_scope.py; test_teaching_point_editing.py; test_artifact_teaching_context.py; test_workspace_lesson_recall.py; and the three exact CI-preservation nodes above. Paths are under backend/tests.

Review cohort: test_conversation_learning.py; test_conversation_learning_routes.py; test_conversation_learning_current_authority.py; test_conversation_learning_authority_writers.py; test_conversation_learning_authority_consumers.py; test_conversation_learning_proposal_peer.py; test_conversation_learning_proposal_faults.py; test_conversation_learning_latest_projection.py.

Native cohort: test_native_lesson_source_freshness.py and api/test_conversation_learning_native_chat.py. All paths are under backend/tests. The seven known failing reader cases were separately rerun against the exact original main56reader module at matching verbosity/full conftest; that is a selected baseline, not a whole-main baseline. No assertion, skip, xfail or workspace-sharing policy was changed to hide them.

The recorded supervisor verified portable-volume/world-storage configuration and maintenance state before creating its new external scratch world. It stopped owned workers below10GiB internal free or after30minutes per cohort. Do not bypass those guards or reproduce the broad workload on a space-constrained laptop. Earlier interrupted/path-normalization attempts remain separate, unqualified records; the final packet must pass its independent staging checks before publication.

## Process and correction evidence

Published child scripts are exact retained executed bytes, including original failed harness versions. They contain local source/scratch paths and are not a standalone portable launcher. The native process proof promoted once, closed the writer, read from a fresh interpreter, changed the actual source message, then read from a different interpreter without candidate GET. The first isolation assertion incorrectly reused the authorized original agent with a foreign workspace hint. Its failure was retained; a separate foreign reader was added and the same once-promoted world resumed without reseeding.

Correction recovery used a byte-verified copy of that completed idle database, public current-principal review of the corrected instruction and a fresh reader. Original database bytes and old journal entry stayed unchanged. These records prove durable context/current-source behavior at their declared boundary; they are not real-model judgment or full task execution.

Raw log/XML/script copies are unchanged. Public JSON reports are explicitly derived: full40/64hex identifiers are shortened with tagged12character prefixes; originals remain private. Git blob locators must resolve to full objects, not be trusted as a self-asserted passing summary. Neither credentials, state.private.json, raw database files nor owner launch configuration belongs in a public packet. No full-main boot, browser, provider, PostgreSQL, multi-worker or app-completion claim is made.


## Final Python3.14 guarded segmentation

The review cohort reached173completed passes before its30minute limit stopped the worker. The original partial log/status/world remain unchanged; no full JUnit existed for that process. Exactly14unfinished node IDs, selected from the completed3.11ordered187case census and verified against the173case prefix, ran in a new guarded world. The native29case cohort had not started and then ran once there. Three logical cohorts therefore use4invocations on3.14. No completed case was repeated and no combined JUnit was manufactured. The independent stager requires exact ordered outcome identity with3.11and the same final345case coverage before it can stage a passing packet.
