# Workbook Runtime

> **Last Updated**: December 27, 2026
>
> **Status**: Implemented and wired. Recalculation uses LibreOffice headless
> when `soffice` is available, with the `formulas` library as a fallback when
> available. Evaluated read APIs report the actual producer, open literal cells
> with openpyxl, and refuse cached-only formula results when no evaluation
> engine produced a recalculation. The root `Dockerfile` installs
> `libreoffice-calc`; `backend/Dockerfile` and `backend/Dockerfile.api` do not.
> This behavior applies to evaluated read APIs, not to ordinary stored/cached
> previews or all Excel reads.

## The Problem

openpyxl is a file-format library — a parser and serializer. It can write
`=SUM(A1:A10)` into a cell, but it **can't evaluate it**. The formula stays
as a literal string until Excel or LibreOffice opens and recalculates the
file. This means:

- **Agents write formulas blind** — they write `=SUM(A1:A10)` but can't see
  that it evaluates to 60 until something recalculates the workbook; a plain
  stored/cached read may return stale or `None` cached values.
- **No structural operations** — inserting a row/column wasn't implemented at
  all. And even if it were, formula references (`A1:A10`) wouldn't update.
- **Rendering is stale** — `xlsx2html` rendered whatever cached values
  openpyxl saw (possibly absent for agent-written files). No conditional
  formatting, no charts, no live evaluation.

The user's critique was precise: *"openpyxl is to an Excel workbook what a
parser is to source code. You need a runtime — something that evaluates the
workbook like Excel would."*

## The Fix

The workbook runtime (`core/workbook_runtime.py`) provides recalculation,
rendering, and structural operations using a three-tier fallback chain.
Evaluated read APIs go through this runtime; ordinary stored/cached previews
and generic Excel reads are separate paths that may still surface cached
values.

```
                    CALCULATED / EVALUATED READS                         CACHED / FILE OPERATIONS
┌────────────────────────────────────────────────────────────┐   ┌────────────────────────────────────────────┐
│ write_cell() saves formulas; recalculate() runs on writes  │   │ ordinary preview, render fallback, or      │
│ get_evaluated_range() / get_formula_result() calls         │   │ direct workbook read outside evaluated-    │
│   recalculate(engine_out=...)                              │   │ read APIs                                  │
│                                                            │   │                                            │
│  1. LibreOffice headless (when available)                  │   │ openpyxl data_only=True reads stored or    │
│  2. formulas library fallback (when available)             │   │ cached values, which may be stale/None for │
│  3. no evaluator → producer openpyxl/none                  │   │ agent-written formulas                     │
└───────────────────────────┬────────────────────────────────┘   └───────────────────────┬────────────────────┘
                            │                                                            │
                            ▼                                                            ▼
      actual producer recorded from engine_out                     displays a stored/cached value;
      (libreoffice / formulas / openpyxl / none)                   not a calculated read
                            │
                            ▼
      openpyxl opens the recalculated file with data_only=True
                            │
             ┌──────────────┴───────────────┐
             │ producer is openpyxl or none? │
             └──────┬─────────────────┬─────┘
                   yes               no
                    │                 │
                    ▼                 │
      requested range contains a      │
      formula or intersects owned     │
      ArrayFormula / DataTableFormula │
      result bounds?                  │
          ┌─────────┴─────────┐       │
         yes                 no       │
          │                   │       │
          ▼                   ▼       ▼
   refuse cached-only   return literal cells   return calculated values
   formula values       + actual producer      + actual producer
```

### Tier 1: LibreOffice headless (full runtime when available)
When `soffice` is on the PATH — the root `Dockerfile` installs
`libreoffice-calc`; `backend/Dockerfile` and `backend/Dockerfile.api` do not:
- **Recalculate**: `soffice --headless --calc --convert-to xlsx` opens the
  workbook in Calc, recalculates formulas Calc can evaluate, and saves the
  result when usable output is produced. If native recalc fails or produces no
  usable workbook for an ordinary `.xlsx`, the runtime can fall back to
  `formulas`.
- **Render to HTML**: `soffice --headless --convert-to html` — LibreOffice
  HTML rendering with evaluated values and supported conditional formatting
  and charts. Rendering can differ from Excel.
- **Structural edits**: `insert_rows`/`insert_cols` via openpyxl, then
  recalculation so formula references and results can be updated where the
  active engine supports it.

The engine that actually handled recalculation is recorded separately from the
configured/preferred engine via `engine_out` (`libreoffice`, `formulas`,
`openpyxl`, or `none`). Callers exposing the engine must report that actual
producer.

### Tier 2: `formulas` library (pure Python fallback)
When `soffice` is unavailable, or native recalc fails for an ordinary `.xlsx`,
and `formulas` is installed:
- Evaluates a subset of Excel functions in-process; coverage is not complete
  Excel parity.
- No rendering (falls back to basic openpyxl HTML table, which uses
  stored/cached values).
- Participates in recalculation after structural edits under the same fallback
  rules.
- If evaluation, save, or cached-value injection fails, the actual producer is
  reported as `none`, not `formulas`.

### Tier 3: openpyxl (file I/O, not an evaluation engine)
openpyxl handles file I/O but does not calculate formulas. Evaluated reads open
the workbook with openpyxl after the recalc attempt; literal cells can still be
read with openpyxl when no evaluation engine is installed.

If the actual producer is `openpyxl` or `none` and the requested range contains
a formula or intersects an owned `ArrayFormula` or `DataTableFormula` result
range, the evaluated read is refused with `Formula evaluation unavailable;
refusing cached values` instead of returning stale cached results. This also
covers cells whose cached values live under an array/data-table descriptor
anchored elsewhere. Literal-only ranges are returned with the actual producer
identified in `engine`.

## Architecture

### Evaluated reads
`WorkbookRuntime.get_evaluated_range()` (and `get_formula_result()`, which
delegates to it) is the evaluated-read path:

1. Call `recalculate(file_path, engine_out=...)` and capture the **actual**
   producer from `engine_out` rather than assuming the preferred engine ran.
2. Open the file with openpyxl using `data_only=True` to read the requested
   range.
3. If the actual producer is `openpyxl` or `none`, inspect raw cells
   (`data_only=False`). Refuse the read when the range contains a formula or
   intersects the owned bounds of an `ArrayFormula`/`DataTableFormula`
   descriptor; unparseable requested bounds are refused conservatively. Only
   populated cells are inspected, so large requested rectangles are not
   materialized merely to look for formulas.
4. On success, return the values together with the actual producer in
   `engine`. Literal-only cells succeed even without a formula engine; formula
   results succeed only when an actual evaluation engine produced them.

This behavior is specific to evaluated read APIs, including the agent tool and
HTTP endpoint below. It does not apply to ordinary stored/cached previews or
all Excel reads, which may still display cached values from the file.

### Write path (with auto-recalc)
`ExcelManager.write_cell()` → saves the formula → calls
`WorkbookRuntime.recalculate()` → reads back with `data_only=True` → returns
both `value` (computed result when an engine produced one) and `formula` (the
expression string).

### Render path
`DocumentRenderer.render_to_html()` for `.xlsx` → calls
`WorkbookRuntime.render_to_html()` → LibreOffice HTML when available (with
supported conditional formatting and charts) or a basic openpyxl HTML table
fallback using stored/cached values.

### Structural operations
`insert_rows`/`insert_columns` → openpyxl shifts cells → `recalculate()`
attempts to update formula references and results through the active engine.

### Opt-in formula warm-up at startup
The API lifespan can optionally call `prewarm_workbook_formulas()` before the
server reports ready. The switch is the
`ATOM_PREWARM_WORKBOOK_FORMULAS` environment variable:

- **Off by default**: unset, empty, or unrecognized values disable warm-up.
- **Explicit opt-in**: `1`, `true`, `yes`, or `on` enable it, case-insensitively
  and with surrounding whitespace ignored. Values such as `false` or `0` keep
  it off.
- **Test mode**: skipped even when the variable is set.
- **Engine scope**: the helper only warms the evaluator when the active engine
  is exactly the pure-Python `formulas` tier; LibreOffice and no-engine setups
  are left untouched.
- **Non-fatal**: exceptions are caught and logged, and startup continues. The
  log reports either `Workbook formulas warm-up succeeded (non-fatal)` or
  `Workbook formulas warm-up skipped or failed (non-fatal)`.

This warm-up is an opt-in startup check only; it does not change the normal
recalculation, read, or render paths.

### Agent tools
- `get_excel_formula_result` — evaluated read path: recalculates with the
  available engine, reports the actual producer, and refuses cached-only
  formula results when no evaluator produced them.
- `insert_excel_rows` / `insert_excel_columns` — structural ops + recalculation
  attempt.
- `recalculate_excel` — attempts full workbook recalculation; the reported
  producer reflects what actually ran.

### API endpoints
- `POST /api/v1/office/excel/recalculate`
- `POST /api/v1/office/excel/insert-rows`
- `POST /api/v1/office/excel/insert-columns`
- `GET /api/v1/office/excel/formula-result` — evaluated read path with the same
  recalculation, actual-producer reporting, and cached-only refusal behavior.

## Key files

| File | Role |
|------|------|
| `backend/core/workbook_runtime.py` | The runtime engine (recalc, render, structural ops) |
| `backend/core/office_service.py` | ExcelManager (write_cell with auto-recalc, renderer) |
| `backend/core/office_sync_service.py` | Canvas sync (renders after recalc) |
| `backend/tools/office_tool.py` | Agent-callable tools |
| `backend/api/office_routes.py` | HTTP API endpoints |
| `Dockerfile` | Installs `libreoffice-calc` in the root production image; `backend/Dockerfile` and `backend/Dockerfile.api` do not install LibreOffice |

## Limitations (honest)

- **Rendering differences**: LibreOffice Calc rendering can differ from Excel
  for advanced conditional formatting rules or chart types.
- **Engine coverage**: `formulas` supports a subset of Excel functions; formula
  results are only as complete as the active engine. Without a working
  evaluation engine, evaluated reads refuse formula cells (including owned
  array/table result ranges) rather than return cached values.
- **Scope of evaluated reads**: The recalculation and refusal behavior applies
  to evaluated read APIs. Ordinary stored/cached previews, the basic render
  fallback, and other direct reads may still display stored or cached values,
  which can be stale or `None`.
- **Chart/table/defined-name mutation**: structural inserts work and trigger
  recalculation, but programmatically creating or editing charts, pivot
  tables, or defined names is not exposed. Recalculation of existing objects
  is best-effort and engine-dependent.
- **Recalc latency**: LibreOffice headless runs out of process and can add
  noticeable latency per recalculation. For high-frequency cell writes (e.g.
  bulk import), use batch writes + a single recalc at the end rather than
  per-cell recalc.
- **No real-time collaborative recalc**: the canvas shows a snapshot after
  each recalc, not a live Google-Sheets-style updating view.

## References

- [Office Automation Guide](../guides/ATOM_OFFICE_AUTOMATION_GUIDE.md)
- [Learning LLM Router](LEARNING_LLM_ROUTER.md) — analogous architecture pattern
