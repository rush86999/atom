# PostgreSQL named-point recovery qualification

A disposable hosted PostgreSQL 15.20 instance produced a physical backup, passed `pg_verifybackup`, and archived the WAL segment containing a named recovery point. Recovery used a second PostgreSQL process with its own data directory and reached that point. Two fresh authenticated API processes opened the pre-point Canvas (200), found the post-point Canvas absent (404), and refused unsigned access (401). The owned container was removed and confirmed absent afterward.

The exact measured source is `df762f125602`. [Hosted run and structural artifacts](https://github.com/rush86999/atom/actions/runs/47153522008). The earlier [startup failure](https://github.com/rush86999/atom/actions/runs/47146467784) is retained. That run timed out before accepting connections. The successful successor enforces and checks 0700 permissions on the restored data directory. The failure report does not independently establish its root cause.

The test used synthetic data, controlled application boot, a disposable container, and separate loopback PostgreSQL ports and data directories. It covers a named restore point with restarted API reads. Production volumes, off-site recovery, retention, failover, and soak remain separate qualifications.

The combined workflow keeps the existing SQL, Office, and vector choices and adds an on-demand PITR choice. This integration changes the selector and combines the branch with the Office/vector harness. The recorded physical evidence belongs to the measured source above.

## Integration with main

The forward merge at `16492a11d` preserves the reviewed workflow and restore script after the Office and vector recovery changes landed in [#1144](https://github.com/rush86999/atom/pull/1144). Compared with main, the PR changes only the workflow, restore script, and this evidence note. The PITR branch of the script matches the code exercised in the original physical recovery. The [integrated PITR diagnostic](https://github.com/rush86999/atom/actions/runs/47204173841) passed at `16492a11d`. The retained result records PostgreSQL 15.20, a verified base backup, WAL replay to `atom_qualification`, and a separate restored data directory. Two fresh API processes each returned 200 for the pre-point Canvas, 404 for the post-point Canvas, and 401 without authentication. The owned container was removed. The workflow and restore script have identical Git blobs on the measured and submitted sources. Standard required checks are tracked separately on the PR.
