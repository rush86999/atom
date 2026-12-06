# Sustained PostgreSQL assignment recovery

A disposable PostgreSQL 16.16 service sustained 360 paired assignment rounds over 3,600.04 seconds. Two persistent application processes submitted the same operation within each pair. A third process reopened and replayed every original assignment. It matched 360 distinct completed assignments to 360 successful episodes with the same agent, tenant and workspace. The original [hosted diagnostic job](https://github.com/rush86999/atom/actions/runs/47600961713/job/145928845293) passed and stopped its service container.

The attached `proof.json` and `source.txt` are the original uploaded receipts. Executed source `612c6c1843f3` has the same backend tree as main `462e9a8727`. The [diagnostic source](https://github.com/rush86999/atom/commit/612c6c1843f30b32dc3bd94eb60fa4444eba90e7) contains the workflow and runner. The test uses a controlled route fixture with an injected actor, synthetic source and fixed delivery material. It verifies sustained paired dispatch and fresh-process replay for that assignment path. It does not exercise a load balancer, production workload, failover, resource growth thresholds, provider traffic, or later runtime changes.

The earlier local attempt stopped at PostgreSQL initialization because the host could not allocate a shared-memory segment. That attempt produced no application result.

## Hosted repeat

The [repeat job](https://github.com/rush86999/atom/actions/runs/47611214258/job/145961087190) passed at source `530e8f2e433f`. It verified 360 paired rounds, 360 distinct completed runs and 360 scoped episodes across three independent processes in 3600.048 seconds. A fresh read and replay verified every run. The original repeat receipts are [proof.json](repeat/proof.json) and [source.txt](repeat/source.txt).

The repeat used the backend from `aba8ceb57`, which was unchanged through `100495217`. The later invoice input-protection merge changed the execution state manager after the repeat started. This evidence applies to the backend tested in the repeat and the same controlled workload boundary described above.
