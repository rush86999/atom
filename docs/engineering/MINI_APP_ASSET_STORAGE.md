# Mini-app asset storage

## Configuration

Mini-app assets default to local storage at `data/mini_apps`. Set
`MINIAPP_STORAGE_LOCAL_ROOT` to an absolute path on a persistent volume in a
self-hosted deployment. `MINIAPP_STORAGE_MAX_OBJECT_BYTES` controls the
per-object limit, which defaults to 50 MiB.

Set `MINIAPP_STORAGE_CLOUD_ENABLED=true` and configure the application's S3 or
R2 bucket to select cloud storage. Atom can fall back to local storage if the
bucket or cloud client cannot be initialized. Verify the effective backend
before serving traffic. Cloud generation creation uses AWS SDK 1.35.5 or newer
and requires the endpoint to support conditional `PutObject` with
`If-None-Match: *`.

## Upgrade and recovery

Apply Alembic revision `20261204_miniapp_asset_key` before starting
workers that publish asset generations. The migration adds a nullable
`storage_key` column. An existing row with a null value continues to serve its
legacy object. An upload or guest write publishes the new object key through
the asset row after writing the object.

Back up the database and asset storage at a consistent recovery point. Keep
published generation objects and legacy keys referenced by restored rows.
Downgrade refuses while any published generation pointers remain. Restoring
an older deployment requires a compatible database and asset backup.

An upload or deletion with an unconfirmed outcome can return HTTP 503 with
`MINI_APP_STORAGE_EFFECT_UNKNOWN`. Read the asset through the application to
check what is currently published before deciding whether to retry.
Unreferenced objects may include in-flight writes or material needed for
recovery. Removing a legacy asset or a generation unpublishes its pointer and retains the bytes.
This version has no automatic orphan cleanup.

Local recovery has controlled process-exit coverage. Cloud conditional
creation has offline SDK coverage. Live S3/R2 and production recovery under
load require separate qualification.
