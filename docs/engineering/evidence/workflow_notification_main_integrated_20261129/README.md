# Main-integrated notification repair

Runtime `059a21e6d` integrates accepted main `f82f1eecf` into PR1084 without rewriting history. The four additive CI conflicts were resolved by retaining both the accepted native-subscription gate and the notification gate, including complete inventory/order metadata. Product diff against main remains the owned-notification async/cancellation repair.

Combined notification, existing workflow-engine, native-subscription and CI-preservation selection: **113 passed, 625 deselected**, 2 warnings, 12.60 seconds on Python3.11/scratch SQLite/owned loopback HTTP. The 625 real-shell variants remain for hosted CI. Exact-head CI must complete anew; older green results are not inherited.

The [original blocking evidence](../workflow_notification_async_20261129/README.md) and [independent cancellation repair](../workflow_notification_cancellation_20261129/README.md) retain their original runtime references and negative records. No source-family acceptance, physical-stop, live provider/account, send/email, schema, deployment or PostgreSQL qualification is inferred.
