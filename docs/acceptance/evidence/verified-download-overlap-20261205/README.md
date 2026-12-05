# Verified artifact download cleanup with overlapping responses

The tested assignment-route blob comes from tree `e601cd2fa7c3be430de8bd1c9ac3b28506b68ab7`, byte-identical to the merge of PR #1212 at main `a98ed64f`. Python 3.11 used the production snapshot creator and ASGI response directly with one synthetic 8.5 MB source and 24 overlapping coroutines.

Six full and six partial responses returned exact bytes, six unsatisfiable ranges returned 416, and six controlled disconnects interrupted partial responses. All per-response snapshot directories were removed, and the original source digest was unchanged. Scope: one process and a synthetic ASGI send callback. This does not measure production throughput or qualify disk exhaustion or multi-worker soak.
