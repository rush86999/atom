# Exact sample revision through the local app

Executed PR #1218 source `d4b00105b` from a fresh scratch database with real HTTP and the cached public FastEmbed asset. The app and the sample runner had outbound networking denied. One sample agent and one assignment were persisted.

The sample consumed the catalog revision matching its uploaded CSV bytes, completed with `232990.00`, and the scoped download returned HTTP 200 and 37,465 bytes. The downloaded DOCX SHA-256 matched the assignment's saved artifact digest.

This covers a fresh run with a warm embedding cache. It does not establish general idempotency after partial completion. The old same-name catalog revision case is separately covered by the quickstart regression.

## Combined first-use release preview

[Preview `ce19ff671`](https://github.com/rush86999/atom/commit/ce19ff671) joins main `4f0f2e6dd`, the README (#1214), the sample loader (#1218), and the Compose changes (#1217). The Python 3.11 quickstart selection passed 24 tests. The exact Docker workflow's rendered configuration checks passed for Standard and Personal Compose on this combined tree.

The public sample ran in a disposable database with loopback-only access. With an empty local embedding cache, upload failed and the database retained zero sample agents and zero assignment runs. Retrying in the same database with a copy of the prepared cache completed one assignment for 232990.00 and downloaded a 37,466-byte Word document whose bytes matched the saved digest. [Readback](combined-release-readback.json). This exercises the sample in a local process and validates the rendered Compose configuration. It does not qualify full Compose startup or hosted checks on this preview.
