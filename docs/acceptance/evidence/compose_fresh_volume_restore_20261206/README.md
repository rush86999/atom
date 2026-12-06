# Fresh-volume Compose recovery

Standard and Personal passed offline backup and restoration into new volumes on disposable GitHub runners. Each run started the original app, registered a synthetic account, and wrote markers to the app and scheduler volumes. After a clean shutdown, the script archived the volumes read-only, compared the restored files to the archive, and started the app on restored storage. API and browser sign-in returned the original account and both markers were present.

| Profile | Executed source | Verified run |
| --- | --- | --- |
| Standard | `f171c6e1b` | [Run 47601985928, job 145932048608](https://github.com/rush86999/atom/actions/runs/47601985928/job/145932048608) |
| Personal | `40e477814` | [Run 47606856973, job 145947329702](https://github.com/rush86999/atom/actions/runs/47606856973/job/145947329702) |

Standard restored PostgreSQL, application data, and scheduler data. Personal restored its SQLite-backed application data and scheduler data and explicitly verified the restored mount names. The [first Personal job](https://github.com/rush86999/atom/actions/runs/47601985928/job/145932048911) copied and compared both volumes, then stopped before startup because Compose rejected the combination of an external volume with an explicit local driver. The successor preserved the configured driver and selected new volume names. The original failure remains available in the linked job.

The JSON receipts are derived from the exact GitHub job metadata and verified success markers. The source commits contain the harness and workflow. This evidence covers cold restore on the two tested Compose profiles. Running scheduler jobs, live production storage, off-site recovery, failover, and retention policies require separate verification.
