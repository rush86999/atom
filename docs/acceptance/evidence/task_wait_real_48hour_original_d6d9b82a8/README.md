# Original assignment after a 48-hour information wait

The controlled trial started one GenericAgent job through the real HTTP route, then stopped the application worker after persisting the pending question. The database, the original clock, and the job, execution, and question identities were retained. The 24-hour check used a fresh worker and a read-only job request. Its zero-call counter describes the controlled harness, whose generation step remained at the original wait.

The initial source was `d6d9b82a8`. The resumed supervisor ran at documentation successor `ee28a89af` with the identical backend tree. The earlier supervisor stopped for an unknown reason. Its replacement validated the original clock and the same pending database state before continuing. The application worker was stopped between phases.

The trial uses an isolated local database, controlled generation and loopback HTTP. This packet covers the original job, one durable effect, and replay behavior after actual elapsed time. Live third-party delivery, independent provider activity measurements, concurrent productive work, PostgreSQL and multi-worker behavior require separate qualification. The original database and raw private logs remain in the retained world.

At the elapsed boundary, the first resume attempt was denied permission to bind the loopback socket before worker startup. A read-only check confirmed the original job and question were still pending and no task had been created. The retry used the same retained database and the original start time with loopback permission.

## Reproduce from the recorded source

Use the pinned source below for a new controlled trial. The original trial's database and clock belong to its retained run. These links match the five source blobs in the evidence manifest.

- [Supervisor](https://github.com/rush86999/atom/blob/ee28a89afa8d340b9ab8f418441465e97c011eb8/backend/tests/process_support/day_scale_information_wait_supervisor.py)
- [Phase driver](https://github.com/rush86999/atom/blob/ee28a89afa8d340b9ab8f418441465e97c011eb8/backend/tests/process_support/day_scale_information_wait_phase.py)
- [Fresh-process worker](https://github.com/rush86999/atom/blob/ee28a89afa8d340b9ab8f418441465e97c011eb8/backend/tests/process_support/day_scale_information_wait_worker.py)
- [Generic wait worker](https://github.com/rush86999/atom/blob/ee28a89afa8d340b9ab8f418441465e97c011eb8/backend/tests/process_support/generic_information_wait_process_worker.py)
- [Generic wait harness](https://github.com/rush86999/atom/blob/ee28a89afa8d340b9ab8f418441465e97c011eb8/backend/tests/test_agent_generic_information_wait_process.py)

The [original work order](https://github.com/rush86999/atom/blob/ee28a89afa8d340b9ab8f418441465e97c011eb8/docs/engineering/work_orders/TASK_WAIT_REAL_48_HOUR_2026_12_01.md) and [initial checkpoint](https://github.com/rush86999/atom/tree/ee28a89afa8d340b9ab8f418441465e97c011eb8/docs/acceptance/evidence/task_wait_real_48hour_started_d6d9b82a8) remain pinned to the draft source. The initial checkpoint includes the original start record, early-resume and duplicate-supervision guards, and its manifest. All five source blob prefixes and three bootstrap artifact prefixes match that commit.
