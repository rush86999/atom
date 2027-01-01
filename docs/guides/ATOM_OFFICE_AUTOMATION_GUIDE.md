# Atom Office Automation & Canvas Co-Editing Guide

Atom provides native, python-based automation and real-time co-editing capabilities for Microsoft Office documents: Word (`.docx`), Excel (`.xlsx`), and PowerPoint (`.pptx`).

No Microsoft Office installation is required. Excel workbooks run through a **formula-evaluating workbook runtime** (`core/workbook_runtime.py`) — LibreOffice headless when available (recalculation, previews and supported structural edits), the pure-Python `formulas` library as a fallback, and openpyxl cached values as a last resort. Word and PowerPoint remain pure-Python (python-docx / python-pptx).

See [WORKBOOK_RUNTIME.md](../architecture/WORKBOOK_RUNTIME.md) for the Excel engine architecture.

---

## Key Features

1. **AI-Native Manipulation**: Core Python libraries edit OpenXML files directly. Excel writes request `WorkbookRuntime.recalculate()`; its status and formula gaps distinguish available results from unevaluated or cached values.
2. **DOM-like Spreadsheet Paths**: Select and write spreadsheet values or formulas using locator paths like `/SheetName/A1`. Formula writes return available values with the recalculation verdict; check it before treating a value as current.
3. **Canvas Co-Editing**: Presents a live, editable document representation, allowing real-time collaboration between the user and the agent. Canvases open in two places: an **embedded panel inside chat** (for office-file co-editing) and a **standalone workspace at `/canvas`** with full CRUD, a side chat panel, and version history. See [Canvas Workspace](#standalone-canvas-workspace) below.
4. **Canvas Sync**: Supported Canvas edits write the bound filesystem source and return a fresh snapshot. Notifications are scheduled separately; their delivery is not the file-write confirmation.
5. **Formula Evaluation**: Excel writes request recalculation through the available engine. Inspect `recalculated`, `recalc_status` and `formula_gaps`; cached values do not prove that current formulas were evaluated. Preview support depends on the workbook and engine.

---

## CLI Reference

Atom OS provides CLI tools under the `office` command group:

### Excel Sheets
- **Read**: `atom-os office excel-read <file_path> [cell_path]`
  - Example: `atom-os office excel-read /data/financials.xlsx /Q1/B5:C12`
- **Write**: `atom-os office excel-write <file_path> <cell_path> <value> [--formula]`
  - Example: `atom-os office excel-write /data/financials.xlsx /Q1/C13 "=SUM(C5:C12)" --formula`

### Word Documents
- **Read**: `atom-os office word-read <file_path>`
- **Write**: `atom-os office word-write <file_path> <content> [--action append|replace] [--target placeholder] [--style Normal]`
  - Example: `atom-os office word-write letter.docx "John Doe" --action replace --target "[Client Name]"`

### PowerPoint Presentations
- **Read**: `atom-os office pptx-read <file_path>`
- **Write**: `atom-os office pptx-write <file_path> <slide_content> [--title "Slide Title"] [--layout-idx 1]`

### Render Previews
- **HTML Render**: `atom-os office render <file_path>`
  - Generates HTML conversion of the document.

---

## API Reference

Endpoints are exposed under the `/api/v1/office` prefix:

- `GET /api/v1/office/excel`: Reads worksheet cells.
- `POST /api/v1/office/excel`: Writes cell value/formula (auto-recalculates and returns computed result).
- `GET /api/v1/office/word`: Reads document paragraphs/tables.
- `POST /api/v1/office/word`: Modifies word file paragraphs or replaces placeholders.
- `GET /api/v1/office/pptx`: Reads presentation shapes and layouts.
- `POST /api/v1/office/pptx`: Appends new slides to presentation.
- `POST /api/v1/office/present`: Opens co-editing canvas panel.
- `POST /api/v1/office/sync-update`: Syncs user edits from Canvas back to filesystem.
- `POST /api/v1/office/excel/recalculate`: Force recalculation of all formulas.
- `POST /api/v1/office/excel/insert-rows`: Insert rows + recalculate to fix references.
- `POST /api/v1/office/excel/insert-columns`: Insert columns + recalculate.
- `GET /api/v1/office/excel/formula-result`: Get computed result of a formula cell.

---

## How It Works: Co-Editing Sync

1. Atom checks access to the active Canvas and its bound file.
2. Atom writes the file, reads back its structured contents and attempts
   to save the Canvas snapshot.
3. Preview and update delivery are best-effort. If a response is
   unsuccessful after a write, inspect the file and Canvas before retrying.

```mermaid
sequenceDiagram
    User->>Canvas UI: Edit a document, sheet, or slide
    Canvas UI->>REST API: POST /api/v1/office/sync-update
    REST API->>REST API: Authenticate and check path, owner, active state, and binding
    REST API->>OfficeSyncService: sync_canvas_to_file()
    OfficeSyncService->>Filesystem: Write the bound file
    OfficeSyncService->>OfficeSyncService: Read the structured snapshot
    OfficeSyncService->>OfficeSyncService: Attempt a Canvas row refresh
    Note over OfficeSyncService,WebSocket: Best-effort fan-out after the file write
    OfficeSyncService->>OfficeSyncService: Render HTML and persist the snapshot plus any available preview as an audit row
    OfficeSyncService->>OfficeSyncService: Refresh the HTML preview on the Canvas row
    OfficeSyncService-->>WebSocket: Schedule canvas and user channel updates and the Canvas page update
    OfficeSyncService-->>REST API: Return the structured content
    REST API-->>Canvas UI: Apply the structured content and retain prior HTML
```

The sync writes the file first, then reads the structured snapshot and
attempts a Canvas row refresh. It then calls `broadcast_file_update`, which
attempts to render HTML, record the snapshot and any preview in the audit
trail, refresh the Canvas preview, and schedule channel and page updates.
A later failure can leave the file changed despite an unsuccessful response.
Inspect the original file and saved Canvas before repeating an uncertain
edit. The direct API returns the structured content. The client applies it
and keeps the prior HTML until a newer preview arrives. Concurrent-writer
and multi-worker behavior require separate verification.

Implementation: [Office routes](../../backend/api/office_routes.py),
[sync service](../../backend/core/office_sync_service.py) and
[workbook runtime](../../backend/core/workbook_runtime.py).

The editable UI (`frontend-nextjs/components/canvas/OfficeFileCanvas.tsx`) renders
from **structured snapshots**, not scraped HTML:

| Format | Edit surface | Sync semantics |
|---|---|---|
| `.xlsx` | Grid with sheet tabs; formula cells flagged from `formulas` map | Cell writes request recalculation; the snapshot carries available values and the recalculation verdict |
| `.docx` | One line = one paragraph | In-place paragraph-text updates retain existing document structure where supported; verify formatting and embedded content for the edited file |
| `.pptx` | Per-slide title/content cards + Add Slide | `slide` / `add_slide` edit types round-trip to the deck |

Agent edits flow the opposite direction: every write tool in
`tools/office_tool.py` calls `notify_file_canvases()` after a successful write,
which re-broadcasts to every active canvas bound to that file. Snapshots arriving
while the user is mid-edit are queued behind an "Agent updated this file" notice
instead of clobbering their work.

`POST /api/v1/office/present` persists (and reuses) a DB `Canvas` row bound to
the file (`content.office_file`), so office canvases are reloadable at
`/canvas/{id}` and `CanvasAudit` rows reference a real parent.

---

## Standalone Canvas Workspace

In addition to the in-chat co-editing panel described above, Atom provides a
**dedicated workspace at `/canvas`** where canvases live outside the chat window.
This is the recommended place to browse and manage canvases created during chat
sessions.

### Routes

| Route | Purpose |
|---|---|
| `/canvas` | Lists every canvas for the current user, filterable by type |
| `/canvas/[id]` | Opens a single canvas with a side-chat panel and version history |

### Capabilities

- **Full CRUD** on canvases (read, list, update, delete and restore). The
  gallery's **New canvas** control creates a blank document. Attach an agent
  and use the canvas file input to bind an Office file; uploading an XLSX
  opens the spreadsheet editor on that same canvas. Agents can also create
  and present canvases from chat.
- **Canvas types include** `sheets`, `email`, `docs`, `coding`, `terminal`,
  `orchestration`, and `generic` (charts live inside `generic`).
- **Side chat panel** ("Agent Co-Editor") for live co-editing: user messages go
  out over HTTP with the current canvas context injected, and agent edits stream
  back over the `canvas:update` WebSocket event.
- **Version history** via the append-only `CanvasAudit` trail — every
  present / update / delete is recorded and viewable per canvas.
- **AI accessibility on every canvas type** — each open canvas registers its
  state under `window.atom.canvas` so agents can read it back synchronously.

### Relationship to office-file co-editing

The standalone workspace and the office automation flow above are **two separate
but interoperating systems**:

- **Office automation** (`/api/v1/office/...`) is **file-backed**: `/present`
  opens a canvas for a `.docx`/`.xlsx`/`.pptx` on disk and `/sync-update` writes
  edits back to that file. The **file is the source of truth**.
- **Standalone `/canvas` workspace** (`/api/canvas/...`) has a database-backed
  record and append-only `CanvasAudit` history. A blank document stores its
  content there. Binding an Office file adopts the file-backed editor and
  sync flow above; the record retains its file binding and structured snapshot.

Both broadcast the same `canvas:update` WebSocket event. Office-file updates
deliver on **both** `canvas:{canvas_id}` (page-scoped subscribers) and
`user:{user_id}` channels, so a canvas presented in chat also appears in the
`/canvas` list and can be opened standalone — where the same editable
OfficeFileCanvas renders from the persisted `Canvas.content` snapshot.

### Deleted canvases and Office access

Deleting a canvas hides it from the default gallery and refuses its bound
Office downloads and updates with HTTP 404. **Show deleted** exposes the
restore control; restoring the canvas reopens its Office access. Files remain
available for restoration rather than being physically removed by canvas deletion.

Path-only Office reads and writes also return 404 when every recognized canvas
binding for that file is deleted. These bindings include the primary Office
file and generated capability exports. A file with another active binding
remains usable, as do legitimate unbound uploads. A binding-lookup failure
returns 503 rather than treating the file as unbound.

An export reference permits download but does not make that export the canvas's
primary editable file for `sync-update`. Explicitly presenting a file without
a canvas ID may create a new canvas; it does not undelete the old one.
