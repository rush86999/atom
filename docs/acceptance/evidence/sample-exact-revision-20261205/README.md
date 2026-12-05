# Exact sample revision through the local app

Executed PR #1218 source `d4b00105b` from a fresh scratch database with real HTTP and the cached public FastEmbed asset. The app and the sample runner had outbound networking denied. One sample agent and one assignment were persisted.

The sample consumed the catalog revision matching its uploaded CSV bytes, completed with `232990.00`, and the scoped download returned HTTP 200 and 37,465 bytes. The downloaded DOCX SHA-256 matched the assignment's saved artifact digest.

This covers a fresh run with a warm embedding cache. It does not establish general idempotency after partial completion. The old same-name catalog revision case is separately covered by the quickstart regression.
