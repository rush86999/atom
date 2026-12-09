# Agent Hybrid Search — BM25 + Vector RRF (Multi-Source)

> **Status:** Phase 1 (documents leg) shipped. The agent's `documents.search`
> is now a real hybrid search engine: BM25 (FTS5) / `ts_rank_cd` (tsvector) +
> vector (LanceDB)
> fused by Reciprocal Rank Fusion (RRF, k=60). Additional legs (episodes,
> turn_facts, reasoning-steps) + `_react_step` auto-injection are named
> follow-ups on the same architecture.
>
> **Last Updated:** Dec 8, 2026
> **Related code:** `core/hybrid_search/` (package), `core/action_registry.py`
> **Cross-references:** [`KNOWLEDGE_VFS.md`](./KNOWLEDGE_VFS.md)

---

## TL;DR

- `documents.search` was hand-weighted substring matching (`"lexical_ranked"`) —
  no semantic retrieval, no BM25. It now fuses **two real legs** via RRF:
  - **Lexical**: BM25 over FTS5 (SQLite) / `ts_rank_cd` over generated
    tsvector+GIN (Postgres)
  - **Vector**: embeddings from the active provider (`EMBEDDING_PROVIDER`;
    default `fastembed`, whose default model is 384-dim; when OpenAI is
    selected, its default model is `text-embedding-3-small`, 1536-dim,
    configurable via `OPENAI_EMBEDDING_MODEL`) → LanceDB ANN
- The LanceDB vector store and Postgres documents were **disconnected silos**
  (timestamp ID vs UUID). A join-key bridge (`pg_document_id` stamped at ingest)
  lets vector hits resolve to `documents.cat` VFS paths.
- This is **one leg** of a planned multi-source service. The RRF fusion layer
  is leg-agnostic; episodes/turn_facts/reasoning-steps legs are additive.
- **Conversations leg (2026-08, P1.3 first slice)**: comms memory
  (emails/Slack/WhatsApp/Teams/Telegram, vector+FTS in `atom_communications`)
  is searched as a third leg and appended as first-class results
  (`source="communication"`, hydrated from the comms record — bridge, don't
  copy). Env-gated via `MEMORY_CONVERSATIONS_LEG` (default on), skipped under
  a document-source filter. Mode label gains `+conversations`.
- **Ops notes**: the FTS5 tables originate in migration
  `20260808_add_documents_fts` and are provisioned at startup (`fts_bootstrap`:
  create table + backfill + sync triggers, including repair of the pre-repair
  unqualified trigger bodies). If they are missing at query time, the lexical
  leg makes a best-effort repair (`lexical_ranker._try_self_heal_fts` →
  `fts_bootstrap.ensure_documents_fts_for_session`). The token-based ILIKE
  fallback (not full-query-string) has several causes — e.g. stopword-only
  queries, a missing bind, or unavailable FTS/tsvector — not only failed
  provisioning. The vector column is sized to the active embedding provider
  (384 for the default FastEmbed model; 1536 when OpenAI
  `text-embedding-3-small` is selected), not a fixed 1536. The comms leg needs
  sentence-transformers (torch) for its 768-dim embeddings; without it the leg
  degrades to empty.

## The three discoverability goals (and where each stands)

| Goal | What it solves | Status |
|---|---|---|
| **Semantic search** | "find docs about X" (ranked, fuzzy) | ✅ shipped (this work) |
| **Precise access + citation** | "show me doc Y line 47" | ✅ shipped (VFS `ls`/`cat`/`grep`) |
| **Topic-organized browsing** | "show me the finance folder" | ❌ future (VFS hierarchy restructure) |

Hybrid search (row 1) and the VFS (row 2) **compose**: search finds the doc,
VFS cites the line.

## Architecture

```
documents.search(query)
  └─ DocumentsHybridSearch.search(query)
       ├─ Lexical leg: search_documents_lexical(db, query)
       │    ├─ SQLite: BM25 over ingested_documents_fts + knowledge_documents_fts
       │    │    (FTS5 external-content + triggers)
       │    └─ Postgres: ts_rank_cd over generated tsvector + GIN
       │       ILIKE fallback for stopword-only queries, missing bind, or
       │       unavailable FTS/tsvector.
       ├─ Vector leg: LanceDBHandler.search("documents", query)
       │    └─ embedding from the active provider (default FastEmbed model
       │       384-dim; OpenAI text-embedding-3-small 1536-dim by default,
       │       overridable via OPENAI_EMBEDDING_MODEL) → ANN
       │       Vector hits resolve to a PG id by exact id, metadata.pg_document_id,
       │       or a <doc_id>::cN chunk's parent → VFS-citable; unresolved hits
       │       stay in the results as bridged:false
       └─ RRF fusion (k=60): rrf(d) = Σ 1/(60 + rank_i) across both legs
            └─ Hydrate from PG (unbridged hits kept and counted)
```

### RRF over weighted-average

RRF is rank-based, so the two legs' incomparable score scales (BM25 vs cosine)
need no normalization. This is why RRF is used instead of the weighted-average
(`0.3*coarse + 0.7*reranked`) the episodes `HybridRetrievalService` uses —
that pattern works when both scores are comparable confidences; BM25 and cosine
are not.

## The join-key bridge (Step 1)

The LanceDB `documents` table and Postgres `IngestedDocument`/`KnowledgeDocument`
were disconnected: LanceDB used `str(timestamp)` as the id; Postgres used
`"doc_<ts>"` (or a UUID). No join key existed.

**Fix:** assign the document id *before* the LanceDB write and pass it as
`doc_id=`, so the LanceDB row id equals the PG row id where a PG row exists.
Stamp `metadata.pg_document_id` + `source_type` for filtering/audit. The three
ingest paths differ:

- **Adapter-ingest** (`auto_document_ingestion.py:1999`) — allocates the PG id
  up front and stamps `source_type:"ingested"`.
- **Pasted text `/ingest`** (`api/document_routes.py:874`) — stamps a scoped
  content identity (`_content_doc_key(content, workspace_id, tenant_id)`) and
  is snapshot-only: it creates no authoritative SQL row, so there is no SQL
  hydration and the hit stays unbridged.
- **File-ingest** (`auto_document_ingestion.py:1689`) — stamps the parent
  `pg_document_id` + `source_type:"file"` and attempts a best-effort SQL mirror
  (`_mirror_pg_row`, line 1741). When the mirror succeeds the hit hydrates
  normally; only unresolved hits stay `bridged:false`.

**Backfill** (`scripts/backfill_lancedb_join_keys.py`): stamps pre-bridge rows
via two heuristic legs in `backfill_matcher.match_pg_row` — an exact
`metadata.external_id` match, then `metadata.file_name` (narrowed by
`metadata.integration_id` when present) with the earliest-created PG row
winning. The matcher has no `source` or time-window leg. Stamps metadata only —
does NOT rewrite the id column (LanceDB is append-only).

## Degradation ladder

| Condition | Label | Behavior |
|---|---|---|
| Both legs return results | `bm25_vector_rrf` | Full hybrid fusion |
| Vector leg empty (no LanceDB/embeddings) | `lexical_only` | Lexical results only |
| Lexical leg empty | `semantic_only` | Vector results only |
| Both empty | `no_results` | Empty list |
| Vector hit has no PG row (unbridged) | (no label change; counted in `stats.unbridged_hits`) | Returned with `bridged:false` and a title from LanceDB metadata |

Never raises — every failure degrades to a labeled empty/partial result.

## Feature flag

`ATOM_KNOWLEDGE_VFS_ENABLED` (default `true`). When `false`, `documents.search`
falls through to `_documents_search_legacy` — the exact pre-hybrid ILIKE path
(kill-switch parity; no `hybrid` key in the response).

## Named follow-ups (NOT in Phase 1)

Each is a new `*SearchLeg` class registered into the same RRF service:
- **Episodes leg** — reuse `HybridRetrievalService.retrieve_semantic_hybrid`
  (episodes have dual vectors: 1536-dim + 384-dim FastEmbed).
- **Turn-facts leg** — the FTS5 `agent_reasoning_steps_fts` already exists;
  add a vector leg if turn-facts get embeddings.
- **Reasoning-steps leg** — `agent_reasoning_steps_fts` (BM25) is live.
- **`_react_step` auto-injection** — inject hybrid-retrieved context into the
  agent's ReAct loop at step start (the recall-experiences injection point).

## Verification

Test coverage lives in:

- [`test_hybrid_join_key.py`](../../backend/tests/core/test_hybrid_join_key.py) — join-key stamps across adapter, pasted-text, and file ingest paths.
- [`test_lexical_ranker.py`](../../backend/tests/core/test_lexical_ranker.py) — FTS5 BM25 ranking + ILIKE fallback.
- [`test_documents_hybrid.py`](../../backend/tests/core/test_documents_hybrid.py) — RRF fusion, resolution/hydration, degradation ladder, unbridged counting.
- [`test_hybrid_backfill_matcher.py`](../../backend/tests/core/test_hybrid_backfill_matcher.py) — backfill matcher legs.
- [`test_documents_search_wired.py`](../../backend/tests/core/test_documents_search_wired.py) — action wiring, label, flag-off parity.
