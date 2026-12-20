"""
ATOM Communication Apps Ingestion Pipeline - LanceDB Integration
Central memory system for all communication data with LanceDB vector storage
"""

import asyncio
from core.asyncio_compat import get_event_loop, iscoroutinefunction
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import base64
import hashlib as _hashlib
import html as _html_mod
import json
import logging
import os
import re as _re_mod
import threading
from typing import Any, Dict, List, Optional, Set, Tuple, Union
import httpx

try:
    import lancedb
    import numpy as np
    import pandas as pd
    import pyarrow as pa
except ImportError:
    lancedb = None
    pa = None
    pd = None
    np = None
    import logging
    logger = logging.getLogger(__name__)
    logger.warning("Heavy dependencies (lancedb, pyarrow, pandas, numpy) not available. Using mocks.")
    from unittest.mock import MagicMock
    lancedb = MagicMock()
    pa = MagicMock()
    pd = MagicMock()
    np = MagicMock()

from pathlib import Path

from core.knowledge_ingestion import get_knowledge_ingestion
from core.lancedb_index_selfheal import ensure_fts_index
from core.lance_write_lock import process_table_write_lock
from .ingestion_models import RecordType

logger = logging.getLogger(__name__)

# Extraction firehose bound (Sep 6, 2026): the poller spawns one
# knowledge-extraction task PER ingested message (plus one communication-
# intelligence task), and the post-reconnect re-walk ran hundreds
# concurrently — the loop drowned in sync LanceDB/SQLite work and every
# endpoint stalled. A small cap keeps the backlog draining while the app
# stays responsive; steady-state mail rates are far below it.
KG_EXTRACT_CONCURRENCY = max(1, int(os.getenv("ATOM_KG_EXTRACT_CONCURRENCY", "3")))
_extraction_semaphores: Dict[int, asyncio.Semaphore] = {}
_extraction_semaphores_lock = threading.Lock()


def _extraction_age_blocked(timestamp: Any) -> bool:
    """True when a message is older than the auto-extraction age budget
    (ATOM_KG_EXTRACT_MAX_AGE_DAYS, default 30; 0 disables the gate).
    Backfilled old mail stays indexed and searchable but does not auto-fire
    the per-message LLM extraction pipelines. Unparseable timestamps never
    gate (extract as before)."""
    try:
        max_age_days = max(0, int(os.getenv("ATOM_KG_EXTRACT_MAX_AGE_DAYS", "30")))
    except ValueError:
        max_age_days = 30
    if not max_age_days:
        return False
    try:
        msg_dt = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
        if msg_dt.tzinfo is None:
            msg_dt = msg_dt.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - msg_dt).total_seconds() / 86400
        return age_days > max_age_days
    except (ValueError, TypeError):
        return False


async def _bounded_extraction(coro: Any) -> Any:
    """Run one extraction coroutine under the per-event-loop concurrency cap."""
    loop_id = id(asyncio.get_running_loop())
    with _extraction_semaphores_lock:
        sem = _extraction_semaphores.get(loop_id)
        if sem is None:
            sem = asyncio.Semaphore(KG_EXTRACT_CONCURRENCY)
            _extraction_semaphores[loop_id] = sem
    async with sem:
        return await coro



_HTML_TAG_RE = _re_mod.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", _re_mod.DOTALL | _re_mod.IGNORECASE)
_HTML_WS_RE = _re_mod.compile(r"[ \t]*\n[ \t\n]*")

# Shared styling-preservation mechanism (core/communication_styling.py):
# link recovery + capped raw-markup storage for EVERY communication app.
# Module-level aliases keep the historical names importable from here.
from core.communication_styling import (  # noqa: E402
    MAX_RAW_CHARS as _MAX_INGEST_HTML_CHARS,
    apply_styling_preservation as _apply_styling_preservation,
    extract_raw_markup as _extract_raw_markup,
    html_to_text as _shared_html_to_text,
    preserve_links as _preserve_links_general,
    preserve_links_in_html as _preserve_links_in_html,
)


def _format_graph_timestamp(dt: datetime) -> str:
    """Format a datetime as a Graph OData UTC ('Z') filter value.

    Fractional seconds are preserved when non-zero: Graph receivedDateTime
    values carry microsecond precision, and truncating a continuation-window
    bound to whole seconds SHRANK it below the true consumed boundary — an
    unconsumed message at 12:00:00.5 fell outside an inclusive
    ``le 12:00:00`` filter and was skipped. The compact form is kept for
    zero-microsecond values so ordinary cursors stay readable in filters.

    Naive datetimes are assumed to be UTC (legacy persisted cursors were
    written tz-less): treating a naive LOCAL wall-clock value as UTC here
    would shift the watermark by the host offset and make incremental polls
    silently skip mail (Sep 2026 — cursors advanced every cycle while the
    store stayed empty).
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


_OUTLOOK_INCREMENTAL_FETCH_PAGES = 5
_OUTLOOK_CATCHUP_FETCH_PAGES = 40
_OUTLOOK_CATCHUP_AFTER = timedelta(days=3)


def _outlook_fetch_page_budget(
    last_fetch: Any, now: Optional[datetime] = None,
) -> int:
    """Graph pages to walk this Outlook poll.

    A cursor far behind "now" drains at the incremental budget (5 pages ≈ 250
    messages), so a long-stopped poller or a fresh connection leaves recent
    mail un-ingested for a long time — live 2026-09-11 the cursor was ~2.5
    months behind, September mail (and its inline attachments) was never
    stored, and the agent could not see the quote image. While behind, allow
    the initial-sync budget so the backlog clears in bounded polls; the
    resume-bound logic still guarantees no message is skipped."""
    if last_fetch is None:
        return _OUTLOOK_CATCHUP_FETCH_PAGES
    try:
        cursor = _coerce_utc_ts(last_fetch)
        if cursor is None:
            return _OUTLOOK_INCREMENTAL_FETCH_PAGES
        ref = now or datetime.now(timezone.utc)
        if (ref - cursor) > _OUTLOOK_CATCHUP_AFTER:
            return _OUTLOOK_CATCHUP_FETCH_PAGES
    except Exception:  # noqa: BLE001 — budget is advisory
        pass
    return _OUTLOOK_INCREMENTAL_FETCH_PAGES


_OUTLOOK_HEAD_FIRST_RUN_DAYS = 2


def _outlook_head_since(
    head_cursor: Any, now: Optional[datetime] = None,
) -> datetime:
    """Lower bound for the newest-first HEAD pass.

    ``head_cursor`` when present (exclusive ``gt``); on first run, a short
    lookback so the first head pass is bounded instead of re-walking history.
    The head pass has NO upper bound — that is the point: it always contains
    the newest mail regardless of how far behind the backfill walk is."""
    if head_cursor is not None:
        coerced = _coerce_utc_ts(head_cursor)
        if coerced is not None:
            return coerced
    return (now or datetime.now(timezone.utc)) - timedelta(
        days=_OUTLOOK_HEAD_FIRST_RUN_DAYS)


def _coerce_utc_ts(value: Any) -> Optional[datetime]:
    """Coerce a persisted cursor / Graph timestamp to an AWARE UTC datetime.

    Naive values are assumed to be UTC (see :func:`_format_graph_timestamp`).
    Returns None for values that cannot be parsed — callers treat that as
    "no cursor" (an initial-sync re-walk) rather than guessing.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except Exception:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return None


def _extract_tables_from_html(html_body: str):
    """Replace <table> elements with markdown and collect structured data.

    Live gap (2026-09-02): Outlook emails carry quote/spec tables as HTML,
    but plain tag-stripping flattened cells into indistinguishable lines —
    agents could not recognize a table in ingested data or rebuild one in
    the email canvas.

    Returns (html_with_markdown_tables, tables) where tables is
    [{"markdown": str, "rows": [[cell, ...]], "n_rows": int, "n_cols": int}].
    Single-column/single-row tables (Outlook signature LAYOUT tables) and
    mostly-empty tables are skipped. bs4 when available; a self-contained
    scanner otherwise. Never raises."""
    tables: List[Dict] = []
    if not html_body or "<table" not in html_body.lower():
        return html_body, tables

    def _cell_text(raw: str) -> str:
        text = _HTML_TAG_RE.sub(" ", _preserve_links_in_html(raw))
        text = _html_mod.unescape(text)
        text = _HTML_WS_RE.sub(" ", text).strip()
        return text.replace("|", "\\|")[:200]

    def _table_data(table_html: str):
        rows: List[List[str]] = []
        # Row/cell splitting works on well-formed email tables (Outlook
        # generates regular markup); a missing </tr> still yields cells.
        for row_m in _re_mod.finditer(r"<tr[^>]*>(.*?)</tr>", table_html, _re_mod.IGNORECASE | _re_mod.DOTALL):
            cells = [
                _cell_text(c)
                for c in _re_mod.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_m.group(1), _re_mod.IGNORECASE | _re_mod.DOTALL)
            ]
            cells = [c for c in cells if c]
            if cells:
                rows.append(cells)
        rows = rows[:30]
        if not rows:
            return None
        n_cols = max(len(r) for r in rows)
        if n_cols < 2:
            return None  # single-column => signature/layout table, not data

        def _row_md(cells: List[str]) -> str:
            padded = cells + [""] * (n_cols - len(cells))
            return "| " + " | ".join(padded) + " |"

        md_lines = [_row_md(r) for r in rows]
        if len(rows) > 1:
            md_lines.insert(1, "|" + "---|" * n_cols)
        markdown = "\n".join(md_lines)
        return {"markdown": markdown, "rows": rows, "n_rows": len(rows), "n_cols": n_cols}

    # bs4 gives reliable nesting/attribute handling; the scanner fallback
    # covers environments without it (tracking outermost tables only).
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html_body, "html.parser")
        for table in soup.find_all("table"):
            if table.find_parent("table"):
                continue  # nested: the outer table's extraction covers it
            data = _table_data(str(table))
            if data:
                tables.append(data)
                table.replace_with(data["markdown"])
        return str(soup), tables
    except ImportError:
        pass
    except Exception:
        return html_body, tables

    # Regex scanner fallback (no bs4)
    result = []
    pos = 0
    lower = html_body.lower()
    idx = lower.find("<table")
    while idx != -1:
        depth = 0
        i = idx
        while i < len(html_body):
            nxt_open = lower.find("<table", i + 1)
            nxt_close = lower.find("</table>", i + 1)
            if nxt_close == -1:
                i = len(html_body)
                break
            if nxt_open != -1 and nxt_open < nxt_close:
                depth += 1
                i = nxt_open
            else:
                if depth == 0:
                    end = nxt_close + len("</table>")
                    break
                depth -= 1
                i = nxt_close
        else:
            end = len(html_body)
        table_html = html_body[idx:end]
        data = _table_data(table_html)
        if data:
            tables.append(data)
            result.append(html_body[pos:idx])
            result.append("\n" + data["markdown"] + "\n")
            pos = end
        nxt = lower.find("<table", end if end > idx else idx + 1)
        if nxt == -1:
            break
        result.append(html_body[pos:nxt])
        pos = nxt
        idx = nxt
    result.append(html_body[pos:])
    return "".join(result), tables


def _html_to_text(html_body: str) -> str:
    """Tag-stripping text conversion with links preserved — delegated to the
    shared styling module. Never raises."""
    return _shared_html_to_text(html_body)


def _html_to_text_with_tables(html_body: str):
    """Table-aware variant: data tables become markdown (readable text for
    FTS/vectors AND an unambiguous table shape for agents), structured rows
    ride in metadata. Never raises."""
    if not html_body or "<table" not in html_body.lower():
        return _html_to_text(html_body), []
    try:
        replaced, tables = _extract_tables_from_html(html_body)
        return _html_to_text(replaced), tables
    except Exception:
        return _html_to_text(html_body), []


# Attachments: text-like formats get a real text layer extracted from
# contentBytes; binary formats (pdf, docx, images) keep name + metadata
# only — a cheap in-process extraction doesn't exist for them.
_TEXT_ATTACHMENT_EXTENSIONS = {
    ".txt", ".csv", ".tsv", ".json", ".md", ".xml", ".html", ".htm",
    ".log", ".yml", ".yaml", ".ini", ".sql", ".py", ".js", ".ts",
    ".css", ".rs", ".go", ".java",
}
_MAX_ATTACHMENT_DECODE_BYTES = 512 * 1024   # don't decode huge payloads
_MAX_ATTACHMENT_TEXT_CHARS = 20_000         # indexed text per attachment

# Inline body images are OCR'd (pasted screenshots/receipts) — everything
# else inline is body markup (logos live in signatures and are filtered by
# the decorative heuristic inside core.email_attachment_ingestion).
_IMAGE_ATTACHMENT_EXTENSIONS = {
    "png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp", "gif",
}
_IMAGE_MIME_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/tiff": "tif",
    "image/bmp": "bmp",
    "image/webp": "webp",
    "image/gif": "gif",
}


def _is_image_attachment(filename: str, content_type: str = "") -> bool:
    """True when the attachment is a raster image (by name or MIME type)."""
    ext = os.path.splitext(filename or "")[1].lstrip(".").lower()
    if ext in _IMAGE_ATTACHMENT_EXTENSIONS:
        return True
    return str(content_type or "").strip().lower().startswith("image/")


def _image_extension_for(content_type: str) -> str:
    return _IMAGE_MIME_EXTENSIONS.get((content_type or "").strip().lower(), "png")


def _attachment_field(attachment: Dict[str, Any], *names: str) -> Any:
    """First non-empty value among camelCase/snake_case key variants."""
    for name in names:
        value = attachment.get(name)
        if value:
            return value
    return None


def _attachment_text_like(attachment: Dict[str, Any]) -> bool:
    """True when the attachment looks like a format we can extract text from."""
    name = (_attachment_field(attachment, "name", "filename") or "").lower()
    ctype = (
        _attachment_field(attachment, "contentType", "content_type", "mimetype", "mime_type")
        or ""
    ).lower()
    ext = os.path.splitext(name)[1]
    return ext in _TEXT_ATTACHMENT_EXTENSIONS or ctype.startswith(
        ("text/", "application/json", "application/xml", "application/yaml")
    )


# Binary-attachment text layer: the shared ingestion service lands Docling
# output in the documents memory index (core.email_attachment_ingestion).
try:
    from core.email_attachment_ingestion import (
        attachment_ingestible as _binary_extension,
        ingest_email_attachment_bytes,
        max_attachments_per_message,
    )
except Exception:  # pragma: no cover — degraded: attachments stay metadata-only
    _binary_extension = None
    ingest_email_attachment_bytes = None
    max_attachments_per_message = None


def _extract_attachment_text(attachment: Dict[str, Any]) -> Optional[str]:
    """Best-effort text layer for one file attachment. Never raises.

    Accepts the payload shapes each poller sees:
    - `contentBytes` — Microsoft Graph file attachments
    - `data`         — Gmail attachments.get (base64url)
    - `content`      — Teams inline file attachments (base64; reference
                       attachments carry a URL here instead and are skipped)

    Returns readable text for text-like formats, or None for binary,
    inline, or oversized attachments.
    """
    data = (
        attachment.get("contentBytes")
        or attachment.get("data")
        or None
    )
    if not data:
        # Teams inline file attachments: base64 payload in `content`
        # (reference attachments hold a URL there — not decodable content).
        if str(attachment.get("contentType") or "").lower() == "reference":
            return None
        content = attachment.get("content")
        if content and not str(content).lower().startswith(("http://", "https://")):
            data = content
    if not data:
        return None
    if attachment.get("isInline", attachment.get("is_inline", False)):
        return None
    if not _attachment_text_like(attachment):
        return None
    try:
        raw = base64.b64decode(data, validate=False)
    except Exception:
        try:
            # Gmail uses base64url.
            raw = base64.urlsafe_b64decode(data + "===")
        except Exception:
            return None
    if not raw or len(raw) > _MAX_ATTACHMENT_DECODE_BYTES:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = raw.decode("latin-1")
        except Exception:
            return None
    if not text:
        return None
    # Binary content that sneaked in under a text extension: reject when
    # the sampled head is mostly non-printable.
    sample = text[:2000]
    printable = sum(ch.isprintable() or ch in "\r\n\t" for ch in sample)
    if sample and printable / len(sample) < 0.9:
        return None
    if len(text) > _MAX_ATTACHMENT_TEXT_CHARS:
        text = text[:_MAX_ATTACHMENT_TEXT_CHARS] + "\n…[truncated]"
    return text



SentenceTransformer = None
_sentence_transformer_checked = False


def _get_sentence_transformer():
    global SentenceTransformer, _sentence_transformer_checked
    if _sentence_transformer_checked:
        return SentenceTransformer
    _sentence_transformer_checked = True
    try:
        from sentence_transformers import SentenceTransformer as _SentenceTransformer

        SentenceTransformer = _SentenceTransformer
    except (ImportError, Exception) as e:
        SentenceTransformer = None
        logger.warning(f"sentence_transformers not available (error: {e}), embeddings will be disabled")
    return SentenceTransformer

class CommunicationAppType(Enum):
    """Supported communication apps for ingestion"""
    WHATSAPP = "whatsapp"
    SLACK = "slack"
    EMAIL = "email"
    TELEGRAM = "telegram"
    DISCORD = "discord"
    SMS = "sms"
    CALLS = "calls"
    MICROSOFT_TEAMS = "microsoft_teams"
    ZOOM = "zoom"
    NOTION = "notion"
    LINEAR = "linear"
    OUTLOOK = "outlook"
    GMAIL = "gmail"
    SALESFORCE = "salesforce"
    ASANA = "asana"
    DROPBOX = "dropbox"
    BOX = "box"
    TABLEAU = "tableau"
    ACCOUNTING = "accounting"
    ZOHO = "zoho"
    XERO = "xero"
    QUICKBOOKS = "quickbooks"
    CRM_LEAD = "crm_lead"
    CRM_DEAL = "crm_deal"

class IngestionStatus(str, Enum):
    INSERTED = "inserted"
    DUPLICATE = "duplicate"
    ERROR = "error"

    @property
    def status(self) -> str:
        return self.value

@dataclass
class CommunicationData:
    """Unified communication data structure"""
    id: str
    app_type: str
    timestamp: datetime
    direction: str  # inbound, outbound, internal
    sender: Optional[str]
    recipient: Optional[str]
    subject: Optional[str]
    content: str
    attachments: List[Dict[str, Any]]
    metadata: Dict[str, Any]
    status: str
    priority: str
    tags: List[str]
    vector_embedding: Optional[List[float]] = None

@dataclass
class IngestionConfig:
    """Configuration for ingestion pipeline"""
    app_type: CommunicationAppType
    enabled: bool
    real_time: bool
    batch_size: int
    ingest_attachments: bool
    embed_content: bool
    retention_days: int
    vector_dim: int = 768
    polling_interval_seconds: int = 30
    user_id: Optional[str] = None

class LanceDBMemoryManager:
    """LanceDB-based memory manager for ATOM"""
    
    def __init__(self, db_path: str = None, workspace_id: Optional[str] = None):
        self.workspace_id = workspace_id or "default"
        # Anchored to backend/ so the store is independent of the launch CWD
        # (same treatment as core/lancedb_handler.py — a root-vs-backend
        # launch previously pointed at two different memory stores).
        base_path = db_path or os.getenv(
            "LANCEDB_URI_BASE",
            os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "data", "atom_memory",
            ),
        )
        self.db_path = Path(base_path) / self.workspace_id
        try:
            self.db_path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            # Pause, don't crash: the store base is a symlink to the
            # portable drive — while the drive is disconnected the symlink
            # dangles and mkdir fails. Construction must still succeed
            # (module-level singletons import at boot; tests import at
            # collection); db stays None and initialize() retries lazily
            # after the drive returns. Observed Sep 5-6, 2026.
            logger.warning(
                f"Memory store path unavailable ({e}) — deferring LanceDB "
                f"init until {self.db_path} is reachable"
            )
        self.db = None
        self.connections_table = None
        self.metadata_table = None
        self.model = None
        # Metadata stats accumulate here and flush on a timer — see
        # _update_metadata (per-message delete+add commits fragmented
        # ingestion_metadata to 413MB once).
        self._metadata_pending: Dict[str, int] = {}
        self._metadata_last_flush = datetime.now()
        # Serializes row-level store surgery (the duplicate-row heal) against
        # in-process table maintenance — compaction rewriting fragments
        # mid-heal would remap the _rowids the heal is about to delete.
        self._store_surgery_lock = threading.Lock()
        
    def initialize(self):
        """Initialize LanceDB connection and tables"""
        try:
            self.db = lancedb.connect(str(self.db_path))

            # Initialize embedding model FIRST — the table schema's vector
            # dimension depends on which embedder is active.
            # Primary: sentence-transformers all-mpnet-base-v2 (768-dim).
            # Fallback: FastEmbed bge-small-en-v1.5 (384-dim, ONNX — no
            # torch). Without a fallback, a broken/missing torch install
            # silently zero-vectorized every message and comm search
            # returned nothing.
            self.model = None
            self._fastembed = None
            self.embedding_dim = 384
            try:
                sentence_transformer = _get_sentence_transformer()
                if sentence_transformer:
                    logger.info("Loading embedding model (all-mpnet-base-v2)...")
                    self.model = sentence_transformer('all-mpnet-base-v2')
                    self.embedding_dim = 768
                    logger.info("Embedding model loaded successfully")
                else:
                    logger.warning("sentence-transformers unavailable — trying FastEmbed")
            except Exception as e:
                logger.warning(f"sentence-transformers load failed ({e}) — trying FastEmbed")
            if self.model is None:
                try:
                    from fastembed import TextEmbedding
                    from core.embedding_service import local_embedding_files_only

                    if local_embedding_files_only():
                        self._fastembed = TextEmbedding(model_name="BAAI/bge-small-en-v1.5", local_files_only=True)
                    else:
                        self._fastembed = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
                    self.embedding_dim = 384
                    logger.info("Using FastEmbed (bge-small, 384-dim) for communication embeddings")
                except Exception as fe:
                    logger.error(f"No embedder available — comm vectors will be zeros: {fe}")

            self._create_connections_table()
            self._create_metadata_table()
            # Converge existing stores to fresh-install state: drop rows the
            # store gate now refuses (id twins, re-stamped content twins).
            # Once per store, marker-guarded; no-op scan on fresh installs.
            self._heal_duplicate_rows()
            logger.info("LanceDB memory manager initialized successfully")
            return True
        except Exception as e:
            logger.error(f"Error initializing LanceDB: {str(e)}")
            return False
    
    def _create_connections_table(self):
        # Cross-process guard: a re-embed migration in another process can
        # replace this table with one commit, and this routine may DROP and
        # recreate it for a dimension change. Take the same per-table lock the
        # handler's writers take so the two cannot interleave.
        with process_table_write_lock(str(self.db_path), "atom_communications"):
            self._create_connections_table_unlocked()

    def _create_connections_table_unlocked(self):
        """Create communications table with vector search"""
        dim = getattr(self, "embedding_dim", 384)
        schema = pa.schema([
            pa.field("id", pa.string()),
            pa.field("app_type", pa.string()),
            pa.field("timestamp", pa.timestamp('us')),
            pa.field("direction", pa.string()),
            pa.field("sender", pa.string()),
            pa.field("recipient", pa.string()),
            pa.field("subject", pa.string()),
            pa.field("content", pa.string()),
            pa.field("attachments", pa.string()),  # JSON string
            pa.field("metadata", pa.string()),     # JSON string
            pa.field("status", pa.string()),
            pa.field("priority", pa.string()),
            pa.field("tags", pa.list_(pa.string())),
            pa.field("vector", pa.list_(pa.float32(), dim)),  # For vector search
            pa.field("search_vector", pa.list_(pa.float32(), dim))  # Primary search vector
        ])

        # Check if table exists
        table_names = self.db.table_names()
        if "atom_communications" not in table_names:
            self.connections_table = self.db.create_table("atom_communications", schema=schema)
            logger.info(f"Created atom_communications table ({dim}-dim vectors)")
        else:
            self.connections_table = self.db.open_table("atom_communications")
            # Self-heal: an existing EMPTY table created for a different
            # embedder dim would reject every insert. Recreate it; a table
            # with rows is left alone (logged) to avoid data loss.
            try:
                existing_dim = str(self.connections_table.schema.field("vector").type)
                if str(dim) not in existing_dim and self.connections_table.count_rows() == 0:
                    self.db.drop_table("atom_communications")
                    self.connections_table = self.db.create_table("atom_communications", schema=schema)
                    logger.info(f"Recreated empty atom_communications at {dim}-dim")
                elif str(dim) not in existing_dim:
                    # Active embedder dim differs from the stored vectors
                    # (e.g. table built under sentence-transformers 768, now
                    # running FastEmbed 384): every insert and vector search
                    # would fail with a dim-mismatch error. Migrate in place —
                    # carry the rows over and re-embed content at the active
                    # dim so history stays searchable.
                    try:
                        rows = self.connections_table.to_arrow().to_pylist()
                        self.db.drop_table("atom_communications")
                        self.connections_table = self.db.create_table(
                            "atom_communications", schema=schema
                        )
                        migrated = 0
                        batch = []
                        for row in rows:
                            vec = self.generate_embedding(row.get("content") or "")
                            row["vector"] = vec
                            row["search_vector"] = vec
                            batch.append(row)
                            if len(batch) >= 100:
                                self.connections_table.add(batch)
                                migrated += len(batch)
                                batch = []
                        if batch:
                            self.connections_table.add(batch)
                            migrated += len(batch)
                        logger.info(
                            f"Migrated atom_communications {existing_dim} -> "
                            f"{dim}-dim ({migrated} rows re-embedded)"
                        )
                    except Exception as migrate_err:
                        logger.error(
                            f"atom_communications dim migration failed "
                            f"({migrate_err}) — leaving the existing table"
                        )
                        try:
                            self.connections_table = self.db.open_table(
                                "atom_communications"
                            )
                        except Exception:
                            pass
            except Exception as dim_err:
                logger.debug(f"dim check skipped: {dim_err}")
            logger.info("Opened existing atom_communications table")
            
        # FTS index for hybrid search. Bare `create_fts_index(replace=True)`
        # is NOT enough: when the on-disk index was written in a format the
        # installed reader rejects it logs "content_idx has version 2 ...
        # ignoring it" and silently full-scans on every boot. The version-aware
        # bootstrap drop+recreates the index only when it is missing or was
        # built by a different lancedb version, and no-ops otherwise.
        if ensure_fts_index(self.connections_table, column="content"):
            logger.info("FTS index enabled on 'content' column")
        else:
            logger.warning("Could not create FTS index (non-fatal)")
    
    def _live_table(self, table_name: str):
        """Re-open a comms table inside a ``process_table_write_lock``.

        Handles cached at ``initialize()`` are pinned to the dataset version
        they opened; a re-embed swap (this process or another) replaces the
        dataset with one commit, and a write through the old handle would
        target the replaced version. Writers must re-resolve after taking the
        lock, exactly like ``LanceDBHandler._resolve_table_for_write``.
        """
        if self.db is None:
            return None
        try:
            table = self.db.open_table(table_name)
        except Exception:
            return None
        if table_name == "atom_communications":
            self.connections_table = table
        elif table_name == "ingestion_metadata":
            self.metadata_table = table
        return table

    def _create_metadata_table(self):
        with process_table_write_lock(str(self.db_path), "ingestion_metadata"):
            self._create_metadata_table_unlocked()

    def _create_metadata_table_unlocked(self):
        """Create metadata table for ingestion pipeline"""
        schema = pa.schema([
            pa.field("app_type", pa.string()),
            pa.field("last_ingested", pa.timestamp('us')),
            pa.field("total_messages", pa.int64()),
            pa.field("config", pa.string()),
            pa.field("status", pa.string()),
        ])
        
        table_names = self.db.table_names()
        if "ingestion_metadata" not in table_names:
            self.metadata_table = self.db.create_table("ingestion_metadata", schema=schema)
            logger.info("Created ingestion_metadata table")
        else:
            self.metadata_table = self.db.open_table("ingestion_metadata")
            logger.info("Opened existing ingestion_metadata table")
    
    def _stored_row_blocked(self, app_type: str, message_id: str, owner: str) -> bool:
        """Durable point lookup: does a row for this id already exist whose
        owner stamp would make it visible to ``owner`` (same owner or
        unstamped)? Mirrors _dedup_messages semantics, but against the
        shared store instead of the per-process seen-id map.

        Why: the seen-id map is process-local, yet multiple uvicorn
        processes share this LanceDB table. On Sep 5, 2026 a second
        manually-started server instance double-polled the same mailbox,
        each instance's state saves reverting the other's cursors, and one
        message was re-ingested 25x. The store is the only cross-process
        authority. Fails OPEN (False) — poll-level dedup still applies —
        so a LanceDB query hiccup can't drop mail."""
        if not message_id or self.connections_table is None:
            return False
        try:
            safe_id = message_id.replace("'", "''")
            safe_app = str(app_type or "").replace("'", "''")
            arrow = (
                self.connections_table.search()
                .where(f"app_type = '{safe_app}' AND id = '{safe_id}'", prefilter=True)
                .limit(1)
                .to_arrow()
            )
            if len(arrow) == 0:
                return False
            md = arrow.column("metadata").to_pylist()[0]
            return self._stored_owner_visible_to(md, str(owner or ""))
        except Exception as e:
            logger.debug(f"Store-level dedup lookup skipped for {message_id}: {e}")
            return False

    @staticmethod
    def _stored_owner_visible_to(metadata_json: Any, owner: str) -> bool:
        """Same visibility contract as _dedup_messages and the id guard:
        an unstamped row is visible to every owner; a row stamped for
        ``owner`` matches; a DIFFERENT owner's row never blocks."""
        stored_owner = ""
        if metadata_json:
            try:
                md_dict = json.loads(metadata_json) if isinstance(metadata_json, str) else metadata_json
                stored_owner = str((md_dict or {}).get("user_id") or "")
            except (ValueError, TypeError):
                stored_owner = ""
        return stored_owner in ("", str(owner or ""))

    def _stored_content_blocked(
        self, app_type: str, owner: str, sender: str, recipient: str,
        subject: str, content: str, timestamp: str,
    ) -> bool:
        """Content-identity leg of the store gate, next to the id guard.

        Some fetch paths stamp a FRESH id on an already-stored message
        (provider id variants across poll/webhook/manual re-fetch). The id
        guard can't see those; the (sender, recipient, subject, body,
        business-timestamp) tuple can — a message genuinely re-sent later
        carries a new timestamp and still ingests (live 2026-09-06: the
        Sep 4 quote existed under two Graph ids, 24min apart). Only rows
        visible to ``owner`` block, same contract as the id guard. Fails
        open — a duplicate re-risks a row, never loses mail."""
        try:
            if self.connections_table is None:
                return False
            if not content or not timestamp:
                return False
            safe = lambda s: str(s or "").replace("'", "''")
            arrow = (
                self.connections_table.search()
                .where(
                    f"app_type = '{safe(app_type)}' AND sender = '{safe(sender)}' "
                    f'AND "timestamp" = \'{safe(timestamp)}\'',
                    prefilter=True,
                )
                .limit(50)
                .to_arrow()
            )
            if len(arrow) == 0:
                return False
            want = {
                "sender": str(sender or ""),
                "recipient": str(recipient or ""),
                "subject": str(subject or ""),
                "body": _hashlib.sha256(str(content).encode("utf-8", "replace")).hexdigest(),
            }
            rows = arrow.to_pylist()
            for row in rows:
                if str(row.get("recipient") or "") != want["recipient"]:
                    continue
                if str(row.get("subject") or "") != want["subject"]:
                    continue
                body = _hashlib.sha256(
                    str(row.get("content") or "").encode("utf-8", "replace")
                ).hexdigest()
                if body != want["body"]:
                    continue
                if self._stored_owner_visible_to(row.get("metadata"), owner):
                    return True
            return False
        except Exception as e:
            logger.debug(f"Content-identity dedup lookup skipped: {e}")
            return False

    _HEAL_MARKER = "__store_heal_comms_dedup_v1"

    def _heal_duplicate_rows(self) -> None:
        # The scan and the _rowid-precise deletes must not be separated by a
        # whole-table re-embed swap (rowids would refer to the replaced
        # dataset) — nor by this process's own concurrent writes.
        with process_table_write_lock(str(self.db_path), "atom_communications"):
            self._heal_duplicate_rows_unlocked()

    def _heal_duplicate_rows_unlocked(self) -> None:
        """One-shot startup reconciliation: drop rows the store gate would
        now refuse, so an existing install converges to the state a fresh
        one starts in — id twins from the multi-process double-poll (Sep 5:
        one message 25x) and identical bodies re-stamped under a new id.
        Group keys mirror the gate exactly ((app_type, id) and
        (app_type, sender, recipient, subject, body-hash, timestamp)), each
        scoped to one owner stamp, since a DIFFERENT owner's row is a
        legitimate copy, not a duplicate. Runs once per store — the marker
        row lives in ingestion_metadata — so fresh installs pay one empty
        scan. Fault-isolated: on failure the store keeps its duplicates and
        the next startup retries."""
        if self._live_table("atom_communications") is None:
            return
        if self._live_table("ingestion_metadata") is None:
            return
        if self.connections_table is None or self.metadata_table is None:
            return
        try:
            marker = (
                self.metadata_table.search()
                .where(f"app_type = '{self._HEAL_MARKER}'", prefilter=True)
                .limit(1)
                .to_arrow()
            )
            if len(marker) > 0:
                return
        except Exception as marker_err:
            logger.warning(
                f"duplicate-row heal marker lookup failed ({marker_err}) — "
                f"skipping heal this startup"
            )
            return

        with self._store_surgery_lock:
            try:
                total = self.connections_table.count_rows()
                if total == 0:
                    self._write_heal_marker(removed=0, id_dups=0, content_dups=0, scanned=0)
                    return
                rows = (
                    self.connections_table.search()
                    .with_row_id(True)
                    .limit(total)
                    .to_arrow()
                    .to_pylist()
                )

                def _owner_stamp(row: Dict[str, Any]) -> str:
                    try:
                        md = row.get("metadata")
                        md = json.loads(md) if isinstance(md, str) else md
                        return str((md or {}).get("user_id") or "")
                    except (ValueError, TypeError):
                        return ""

                def _body_hash(row: Dict[str, Any]) -> str:
                    return _hashlib.sha256(
                        str(row.get("content") or "").encode("utf-8", "replace")
                    ).hexdigest()

                keep: Dict[Tuple, int] = {}
                redundant: List[int] = []
                id_dups = content_dups = 0
                for row in rows:
                    rid = row.get("_rowid")
                    stamp = _owner_stamp(row)
                    id_key = ("id", str(row.get("app_type") or ""), str(row.get("id") or ""), stamp)
                    if id_key in keep:
                        redundant.append((rid, "id"))
                        id_dups += 1
                        continue
                    keep[id_key] = rid
                    content_key = (
                        "content", str(row.get("app_type") or ""),
                        str(row.get("sender") or ""), str(row.get("recipient") or ""),
                        str(row.get("subject") or ""), _body_hash(row),
                        str(row.get("timestamp") or ""), stamp,
                    )
                    if content_key in keep:
                        redundant.append((rid, "content"))
                        content_dups += 1
                        continue
                    keep[content_key] = rid

                if redundant:
                    # Delete promptly after the scan: compaction between the
                    # two would remap _rowids. The store keeps 7 days of
                    # versions (maintenance cleanup_old_versions), so any
                    # mistake here is time-travel recoverable.
                    for i in range(0, len(redundant), 500):
                        batch = redundant[i:i + 500]
                        predicate = "_rowid IN (" + ",".join(str(r[0]) for r in batch) + ")"
                        self.connections_table.delete(predicate)
                    logger.warning(
                        f"Duplicate-row heal: removed {len(redundant)} redundant rows "
                        f"from atom_communications ({id_dups} id twins, "
                        f"{content_dups} re-stamped content twins) of {total} scanned"
                    )
                self._write_heal_marker(
                    removed=len(redundant), id_dups=id_dups,
                    content_dups=content_dups, scanned=total,
                )
            except Exception as heal_err:
                logger.error(f"Duplicate-row heal failed (will retry next startup): {heal_err}")

    def _write_heal_marker(self, removed: int, id_dups: int, content_dups: int, scanned: int) -> None:
        try:
            with process_table_write_lock(str(self.db_path), "ingestion_metadata"):
                table = self._live_table("ingestion_metadata")
                if table is None:
                    return
                table.add([{
                    "app_type": self._HEAL_MARKER,
                    "last_ingested": datetime.now(),
                    "total_messages": int(removed),
                    "config": json.dumps({
                        "id_duplicates_removed": id_dups,
                        "content_duplicates_removed": content_dups,
                        "rows_scanned": scanned,
                    }),
                    "status": "done",
                }])
        except Exception as marker_err:
            # Without the marker the heal re-runs next startup — harmless
            # (a healed store scans clean) but noisy.
            logger.warning(f"Could not persist duplicate-row heal marker: {marker_err}")

    def ingest_communication(self, data: CommunicationData) -> bool:
        status = self.ingest_communication_with_status(data)
        if status == IngestionStatus.INSERTED:
            self._invalidate_vfs_rows_cache()
        return status != IngestionStatus.ERROR

    def ingest_communication_with_status(self, data: CommunicationData) -> IngestionStatus:
        try:
            owner = ""
            if isinstance(data.metadata, dict):
                owner = str(data.metadata.get("user_id") or "")
            if self._stored_row_blocked(data.app_type, data.id, owner):
                try:
                    setattr(data, "_ingestion_status", IngestionStatus.DUPLICATE)
                except Exception:
                    pass
                logger.info(
                    f"Skipped duplicate communication {data.id} — row already "
                    f"present in store (cross-process guard)"
                )
                return IngestionStatus.DUPLICATE
            if self._stored_content_blocked(
                data.app_type, owner, data.sender, data.recipient,
                data.subject, data.content, data.timestamp,
            ):
                try:
                    setattr(data, "_ingestion_status", IngestionStatus.DUPLICATE)
                except Exception:
                    pass
                logger.info(
                    f"Skipped communication {data.id} — identical content "
                    f"already stored under a different id (content-identity guard)"
                )
                return IngestionStatus.DUPLICATE

            data.content, data.metadata = _apply_styling_preservation(
                data.content, data.metadata
            )

            record = {
                "id": data.id,
                "app_type": data.app_type,
                "timestamp": data.timestamp,
                "direction": data.direction,
                "sender": data.sender,
                "recipient": data.recipient,
                "subject": data.subject,
                "content": data.content,
                "attachments": json.dumps(data.attachments),
                "metadata": json.dumps(data.metadata),
                "status": data.status,
                "priority": data.priority,
                "tags": data.tags,
                "vector": data.vector_embedding or [0.0] * self.embedding_dim,
                "search_vector": data.vector_embedding or [0.0] * self.embedding_dim
            }

            with process_table_write_lock(str(self.db_path), "atom_communications"):
                table = self._live_table("atom_communications")
                if table is None:
                    raise RuntimeError("atom_communications table unavailable")
                table.add([record])
            self._update_metadata(data.app_type, 1)
            self._invalidate_vfs_rows_cache()
            try:
                setattr(data, "_ingestion_status", IngestionStatus.INSERTED)
            except Exception:
                pass
            logger.info(f"Ingested communication {data.id} from {data.app_type}")
            return IngestionStatus.INSERTED
        except Exception as e:
            try:
                setattr(data, "_ingestion_status", IngestionStatus.ERROR)
            except Exception:
                pass
            logger.error(f"Error ingesting communication: {str(e)}")
            return IngestionStatus.ERROR

    def ingest_generic_record(self, record_data: Any) -> bool:
        """Ingest a generic record (lead, contact, etc.) into LanceDB memory"""
        try:
            # For simplicity, we currently map generic records to the communications table
            # but with different metadata and record type markers.
            # In a more advanced version, we might use separate tables.

            # Same cross-process id gate as ingest_communication — webhook
            # redelivery and re-polled records were reaching the table via
            # this path with the guard only covering communications.
            owner = ""
            if isinstance(record_data.metadata, dict):
                owner = str(record_data.metadata.get("user_id") or "")
            if self._stored_row_blocked(record_data.app_type, record_data.id, owner):
                logger.info(
                    f"Skipped duplicate generic record {record_data.id} — row "
                    f"already present in store (cross-process guard)"
                )
                return True

            # Styling preservation net — same contract as
            # ingest_communication, for the unified-record path.
            record_data.content, record_data.metadata = _apply_styling_preservation(
                record_data.content, record_data.metadata
            )

            # Map AtomRecordData to a format compatible with atom_communications table
            record = {
                "id": record_data.id,
                "app_type": record_data.app_type,
                "timestamp": record_data.timestamp,
                "direction": "internal", # Generic records are internal state
                "sender": "system",
                "recipient": "user",
                "subject": f"{record_data.record_type.value.title()}: {record_data.id}",
                "content": record_data.content,
                "attachments": "[]",
                "metadata": json.dumps({
                    **(record_data.metadata or {}),
                    "record_type": record_data.record_type.value,
                    "atom_unified_ingestion": True
                }),
                "status": "completed",
                "priority": "normal",
                "tags": [record_data.record_type.value],
                "vector": record_data.vector_embedding or self.generate_embedding(record_data.content),
                "search_vector": record_data.vector_embedding or self.generate_embedding(record_data.content)
            }
            
            # Add to database
            with process_table_write_lock(str(self.db_path), "atom_communications"):
                table = self._live_table("atom_communications")
                if table is None:
                    raise RuntimeError("atom_communications table unavailable")
                table.add([record])
            
            # Update metadata
            self._update_metadata(record_data.app_type, 1)
            self._invalidate_vfs_rows_cache()
            
            logger.info(f"Ingested generic record {record_data.id} ({record_data.record_type.value}) from {record_data.app_type}")
            return True
            
        except Exception as e:
            logger.error(f"Error ingesting generic record: {str(e)}")
            return False
    
    def ingest_batch(self, data_list: List[CommunicationData]) -> bool:
        """Ingest batch of communications. Delegates item-by-item to
        ingest_communication so every row passes the same cross-process
        guards — a bulk .add() here used to bypass them entirely."""
        try:
            ingested = sum(1 for data in data_list if self.ingest_communication(data))
            logger.info(f"Ingested batch of {ingested}/{len(data_list)} communications")
            return True

        except Exception as e:
            logger.error(f"Error ingesting batch: {str(e)}")
            return False
    
    def generate_embedding(self, text: str) -> List[float]:
        """Generate embedding for text content (mpnet → fastembed → zeros)"""
        dim = getattr(self, "embedding_dim", 384)
        try:
            if self.model:
                return self.model.encode(text).tolist()
            if getattr(self, "_fastembed", None) is not None:
                embeddings = list(self._fastembed.embed([text]))
                if embeddings:
                    return embeddings[0].tolist()
            logger.warning("Embedding model not initialized, returning zero vector")
            return [0.0] * dim
        except Exception as e:
            logger.error(f"Error generating embedding: {e}")
            return [0.0] * dim

    def search_communications(self, query: str, limit: int = 10, app_type: str = None, tag: str = None, direction: str = None, owner_user_id: Optional[str] = None) -> List[Dict]:
        """Search communications using hybrid search (vector + FTS).

        owner_user_id enforces the mailbox-ownership boundary on retrieval:
        records stamped with a different owner's user_id are dropped. Records
        with no owner stamp (legacy rows, webhook sources that don't stamp)
        stay visible so existing corpora don't vanish from recall. None (the
        default) means unfiltered — internal/background callers only.
        """
        try:
            if self.connections_table is None:
                logger.error("Connections table not initialized")
                return []
                
            # Generate query embedding for vector search
            query_vector = self.generate_embedding(query)
            
            # Perform hybrid search if FTS is available
            # In LanceDB, hybrid search is done by calling search() with a vector
            # and then filtering or using text search.
            # However, the most direct way for hybrid is often combining results or using the search API
            # with both text and vector if the version supports it directly.
            
            # For older lancedb, we might do:
            # search_builder = self.connections_table.search(query_vector, vector_column_name="vector")
            
            # For newer lancedb (hybrid):
            # Perform hybrid search
            try:
                # LanceDB 0.25.x hybrid search syntax: search(None, query_type="hybrid").vector(v).text(t)
                search_builder = (
                    self.connections_table.search(None, query_type="hybrid", vector_column_name="vector")
                    .vector(query_vector)
                    .text(query)
                    .limit(limit)
                )
            except Exception as e:
                logger.warning(f"Hybrid search failed, falling back to pure vector search: {e}")
                search_builder = self.connections_table.search(query_vector, vector_column_name="vector").limit(limit)
            
            if app_type:
                search_builder = search_builder.where(f"app_type = '{app_type}'")
            
            if tag:
                # Use array_has_any for tag filtering in LanceDB
                search_builder = search_builder.where(f"array_has_any(tags, ['{tag}'])")

            if direction:
                # Actor-provenance filter on the existing column: "inbound"
                # -> external actors, "outbound" -> employee side.
                safe_direction = str(direction).replace("'", "''")
                search_builder = search_builder.where(f"direction = '{safe_direction}'")
            
            results = search_builder.to_pandas()
            records = results.to_dict('records')

            # FTS merge: the vector+FTS fusion under-ranks exact-token hits
            # for rare tokens (live 2026-09-02: 'jschulz' — an address
            # local-part — matched the thread via pure FTS but the fused
            # ranking buried it under semantic noise). ADDRESS-like tokens
            # get a dedicated FTS query prepended (a person's address is the
            # strongest "find their email" signal there is); remaining FTS
            # rows follow, deduped by id.
            try:
                fts_rows = (
                    self.connections_table.search(query[:500], query_type="fts")
                    .limit(limit)
                    .to_pandas()
                    .to_dict('records')
                )
                _addresses = _re_mod.findall(r"[\w.+-]+@[\w.-]+", query)
                _addr_tokens = _addresses + [
                    t.split("@")[0] for t in _addresses
                    if len(t.split("@")[0]) >= 5
                ]
                seen_ids = set()
                prioritized: List[Dict] = []
                for tok in _addr_tokens[:2]:
                    try:
                        for r in (
                            self.connections_table.search(tok, query_type="fts")
                            .limit(limit)
                            .to_pandas()
                            .to_dict('records')
                        ):
                            rid = str(r.get("id"))
                            if rid not in seen_ids:
                                seen_ids.add(rid)
                                prioritized.append(r)
                    except Exception:
                        continue
                fts_ids = {str(r.get("id")) for r in fts_rows + prioritized}
                records = (
                    prioritized[:limit]
                    + [r for r in fts_rows if str(r.get("id")) not in seen_ids][:limit]
                    + [
                        r for r in records
                        if str(r.get("id")) not in fts_ids
                    ][:limit]
                )
            except Exception as fts_merge_err:
                logger.debug(f"FTS merge skipped: {fts_merge_err}")

            records = [
                r for r in records
                if not (
                    str(r.get("sender") or "") == "system"
                    and _re_mod.match(r"Message \d+ in conversation", str(r.get("content") or ""))
                )
            ]

            return _filter_communication_records_by_owner(records, owner_user_id)

        except Exception as hybrid_err:
            # Dim mismatch (query embedder vs stored vectors) or any other
            # hybrid failure used to discard the lexical matches too — every
            # comm search returned [] and chat answered from unrelated memory.
            # Retry FTS-only before giving up.
            try:
                if self.connections_table is None:
                    return []
                fts_results = (
                    self.connections_table.search(query[:500], query_type="fts")
                    .limit(limit)
                    .to_pandas()
                )
                logger.warning(
                    f"hybrid comm search failed ({str(hybrid_err)[:120]}) — "
                    f"FTS-only fallback returned {len(fts_results)} rows"
                )
                return _filter_communication_records_by_owner(
                    fts_results.to_dict('records'), owner_user_id
                )
            except Exception as fts_err:
                logger.error(f"Error searching communications: {fts_err}")
                return []
    
    def get_communications_by_app(self, app_type: str, limit: int = 100) -> List[Dict]:
        """Get communications by app type"""
        try:
            results = self.connections_table.search().where(f"app_type = '{app_type}'").limit(limit).to_pandas()
            
            if not results.empty:
                # Sort in Pandas as LanceDB sorting in where clause can be finicky
                results = results.sort_values("timestamp", ascending=False)
            return results.to_dict('records')
        except Exception as e:
            logger.error(f"Error getting communications by app: {str(e)}")
            return []
    
    def get_communications_by_timeframe(self, start_date: datetime, end_date: datetime) -> List[Dict]:
        """Get communications within time frame"""
        try:
            # Use ISO format for timestamps in filters
            start_str = start_date.strftime('%Y-%m-%dT%H:%M:%S.%f')
            end_str = end_date.strftime('%Y-%m-%dT%H:%M:%S.%f')
            filter_query = f"timestamp >= to_timestamp('{start_str}') AND timestamp <= to_timestamp('{end_str}')"
            results = self.connections_table.search().where(filter_query).to_pandas()
            return results.to_dict('records')
        except Exception as e:
            logger.error(f"Error getting communications by timeframe: {str(e)}")
            return []
    
    METADATA_FLUSH_INTERVAL_SECONDS = 60

    @staticmethod
    def _invalidate_vfs_rows_cache() -> None:
        """Drop the knowledge VFS's cached store reads after a WRITE.

        The VFS caches projected whole-store reads for a short TTL (15s
        default) because agents hit ls → grep → cat in one turn. Without this
        hook a just-ingested message stayed invisible to the agent for the
        rest of that window — the on-demand ingest fallback ("search missed →
        pull the message → re-run the search") would pull a message and then
        re-read a cache that predates it.

        Resolves the provider from the VFS registry (not a fresh instance) so
        it clears the cache the agent actually reads from, and only when a
        provider has already been constructed — no registration side effects
        from the write path. Never raises: ingestion must not fail because a
        cache could not be cleared.
        """
        try:
            from core.vfs_registry import get_provider

            provider = get_provider("knowledge")
            if provider is not None:
                provider.invalidate_rows_cache()
        except Exception as e:  # noqa: BLE001 — hygiene, never fatal
            logger.debug(f"VFS rows cache invalidation skipped: {e}")

    def _update_metadata(self, app_type: str, message_count: int):
        """Update ingestion metadata (throttled).

        Each flush is a delete+add — two Lance commits — and the poller used
        to do that PER MESSAGE, fragmenting ingestion_metadata to 413MB here.
        Counts now accumulate in memory and flush at most once a minute, plus
        an explicit flush at each poll-cycle end and before maintenance."""
        self._metadata_pending[app_type] = (
            self._metadata_pending.get(app_type, 0) + message_count
        )
        elapsed = (datetime.now() - self._metadata_last_flush).total_seconds()
        if elapsed >= self.METADATA_FLUSH_INTERVAL_SECONDS:
            self._flush_metadata()

    def _flush_metadata(self):
        with process_table_write_lock(str(self.db_path), "ingestion_metadata"):
            if self._live_table("ingestion_metadata") is None:
                return
            self._flush_metadata_unlocked()

    def _flush_metadata_unlocked(self):
        """Write accumulated per-app counts to ingestion_metadata. Best-effort:
        a crash can lose the last minute of stats (never message data)."""
        if getattr(self, "metadata_table", None) is None:
            return  # store not opened yet — keep counts pending for the next flush
        pending, self._metadata_pending = self._metadata_pending, {}
        self._metadata_last_flush = datetime.now()
        for app_type, count in pending.items():
            try:
                existing = self.metadata_table.search().where(
                    f"app_type = '{app_type}'"
                ).to_pandas()

                if len(existing) > 0:
                    current_count = existing.iloc[0]['total_messages']
                    update_data = {
                        "app_type": app_type,
                        "last_ingested": datetime.now(),
                        "total_messages": current_count + count,
                        "status": "active"
                    }
                    self.metadata_table.delete(f"app_type = '{app_type}'")
                    self.metadata_table.add([update_data])
                else:
                    metadata = {
                        "app_type": app_type,
                        "last_ingested": datetime.now(),
                        "total_messages": count,
                        "config": "{}",
                        "status": "active"
                    }
                    self.metadata_table.add([metadata])
            except Exception as e:
                logger.error(f"Error updating metadata for {app_type}: {str(e)}")

    def _maintain_tables(self):
        """Compact fragments and purge superseded versions on the comms tables.

        The poller commits one fragment per message; un-vacuumed that grew
        atom_communications to 27GB of fragments + version manifests here
        (Aug 2026). optimize() folds small fragments; cleanup_old_versions()
        deletes unreachable ones (needs the optional pylance package)."""
        try:
            if self.db is None:
                self.initialize()
            if self.db is None:
                return
            table_names = self.db.table_names()
        except Exception as e:
            logger.warning(f"LanceDB maintenance skipped (no store): {e}")
            return

        for name in ("atom_communications", "ingestion_metadata"):
            if name not in table_names:
                continue
            try:
                # Compaction rewrites fragments (may renumber _rowids) and
                # cleanup deletes versions; both must exclude a concurrent
                # re-embed swap in this or another process.
                with process_table_write_lock(str(self.db_path), name):
                    table = self.db.open_table(name)
                    table.optimize()
                    try:
                        table.cleanup_old_versions(older_than=timedelta(days=7))
                    except ImportError:
                        logger.info(
                            "pylance not installed — skipping version cleanup "
                            "(pip install pylance)"
                        )
                logger.info(f"LanceDB maintenance: {name} ok")
            except Exception as e:
                logger.warning(f"LanceDB maintenance for {name} failed: {e}")
        self._flush_metadata()


def derive_actor(message_data: Dict[str, Any]) -> tuple:
    """
    Actor provenance for a comm record (P0.4 §7 follow-up): who produced the
    content. "employee" = our side (agent/human operator, outbound);
    "external" = the customer/third party (inbound) — conservative default.
    Returns (actor_type, actor_id).
    """
    direction = str((message_data or {}).get("direction") or "inbound").strip().lower()
    actor_id = (message_data or {}).get("sender") or (message_data or {}).get("from")
    if direction == "outbound":
        return ("employee", actor_id)
    return ("external", actor_id)


def parse_message_timestamp(message_data: Dict[str, Any]) -> datetime:
    """Best-effort received-time extraction shared by mail fetchers.

    Resolution order: a ready ``timestamp``, the RFC 2822 ``Date`` header,
    ``internalDate`` (Gmail, ms since epoch — naive int() parsing produced
    dates in the year 50k), then poll time. Never raises."""
    msg = message_data or {}

    ts = msg.get("timestamp")
    if isinstance(ts, datetime):
        return ts
    if isinstance(ts, (int, float)) or (
        isinstance(ts, str) and ts.replace(".", "", 1).isdigit()
    ):
        try:
            seconds = float(ts)
            if seconds > 1e12:  # ms-since-epoch
                seconds /= 1000.0
            return datetime.fromtimestamp(seconds)
        except Exception:
            pass

    date_header = msg.get("date")
    if date_header:
        try:
            from email.utils import parsedate_to_datetime

            parsed = parsedate_to_datetime(str(date_header))
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone().replace(tzinfo=None)
            return parsed
        except Exception:
            pass

    internal_date = msg.get("internalDate")
    if internal_date:
        try:
            seconds = float(internal_date)
            if seconds > 1e12:
                seconds /= 1000.0
            return datetime.fromtimestamp(seconds)
        except Exception:
            pass

    return datetime.now()


def _message_owner_stamp(message_data: Dict[str, Any]) -> str:
    """The owner a message record is/would be stamped with ("" = unstamped).

    Mirrors what the normalizer stores in metadata.user_id — the poller
    stamps the mailbox owner there so ownership-scoped search can enforce
    the per-account boundary."""
    md = message_data.get("metadata")
    if isinstance(md, dict):
        return str(md.get("user_id") or "")
    return ""


def _extract_email_values(*fields: Any) -> List[str]:
    """All email addresses present in the given (possibly comma-joined)
    sender/recipient fields."""
    values: List[str] = []
    for field in fields:
        if field:
            values.extend(_re_mod.findall(r"[\w.+-]+@[\w.-]+", str(field)))
    return values


class CommunicationIngestionPipeline:
    """Main ingestion pipeline for all communication apps"""
    
    def __init__(self, memory_manager: LanceDBMemoryManager):
        self.memory_manager = memory_manager
        self.ingestion_configs = {}
        self.active_streams = {}
        self.fetch_timestamps = {}  # Track last fetch time for each app
        self.app_configs = {}  # Store app-specific configurations
        self.webhook_enabled = {}  # Track which apps have webhooks enabled

        # Poll dedup state: persisted cursors + known message ids, tracked
        # PER APP as id -> owner ("" = unstamped row, visible to every
        # owner). The cursor used to be memory-only, so every restart
        # re-fetched the newest page and re-added it — one table on this dev
        # machine grew to 21k duplicate rows / 20GB of Lance version
        # manifests (Aug 2026). Owner attribution matters: rows stamped with
        # a user_id that no longer exists (the 2026-09-04 live-DB wipe left
        # the Lance store full of dead-owner stamps) must NOT shadow
        # re-ingestion for the live owner — the agent's search is
        # ownership-scoped, so dead-stamped rows are invisible and only a
        # fresh ingest under the live stamp makes mail findable again.
        self._seen_message_ids: Dict[str, Dict[str, str]] = {}
        # The map is mutated from the event loop (poller) and from worker
        # threads (maintenance-loop reconciliation) — serialize access.
        self._seen_state_lock = threading.RLock()
        self._seen_ids_loaded = False
        self._fetch_state_path = (
            Path(str(getattr(memory_manager, "db_path", "./data/atom_memory")))
            / "poll_fetch_state.json"
        )
        self._load_fetch_state()

        # Maintenance state: the poller commits one fragment per message, so
        # table health needs a periodic optimize + version purge (see
        # memory_manager._maintain_tables) — un-vacuumed, atom_communications
        # grew to 27GB of fragments/manifests here once (Aug 2026).
        self._maintenance_task: Optional[asyncio.Task] = None

        # Import webhook processor (lazy import to avoid circular dependency)
        try:
            from core.webhook_handlers import get_webhook_processor
            self.webhook_processor = get_webhook_processor()
            # Register callback for webhook messages
            self.webhook_processor.register_message_callback(self._handle_webhook_message)
            logger.info("Webhook processor initialized and callback registered")
        except ImportError:
            self.webhook_processor = None
            logger.warning("Webhook handlers not available, real-time ingestion disabled")

    def _load_fetch_state(self) -> None:
        """Restore fetch cursors + per-app, per-owner seen message ids."""
        try:
            if self._fetch_state_path.exists():
                data = json.loads(self._fetch_state_path.read_text() or "{}")
                for key, ts in (data.get("fetch_timestamps") or {}).items():
                    parsed = _coerce_utc_ts(ts)
                    if parsed is not None:
                        self.fetch_timestamps[key] = parsed
                by_owner = data.get("seen_message_ids_by_owner") or {}
                self._seen_message_ids = {
                    str(app): {
                        str(i): str(owner)
                        for owner, ids in per_app.items()
                        if isinstance(ids, list)
                        for i in ids
                    }
                    for app, per_app in by_owner.items()
                    if isinstance(per_app, dict)
                }
                if data.get("seen_message_ids") or data.get("seen_message_ids_by_app"):
                    # Legacy formats (flat list / per-app without owner
                    # attribution): ids can't be attributed to an owner, so
                    # they are discarded — the boot reconciliation re-seeds
                    # from the durable store, which is authoritative.
                    logger.info(
                        "Ignored legacy seen-id list in poll fetch state; "
                        "store reconciliation re-seeds it"
                    )
                logger.info(
                    f"Restored poll fetch state: {len(self.fetch_timestamps)} cursors, "
                    f"{sum(len(m) for m in self._seen_message_ids.values())} known "
                    f"message ids across {len(self._seen_message_ids)} app(s)"
                )
        except Exception as e:
            logger.warning(f"Could not restore poll fetch state: {e}")

    def _save_fetch_state(self) -> None:
        """Persist fetch cursors + bounded per-owner seen-id map (atomic write)."""
        try:
            by_owner: Dict[str, Dict[str, List[str]]] = {}
            for app, id_owner in self._seen_message_ids.items():
                for message_id, owner in id_owner.items():
                    per = by_owner.setdefault(app, {}).setdefault(owner, [])
                    if len(per) < 20000:
                        per.append(message_id)
            payload = {
                "fetch_timestamps": {
                    k: v.isoformat() for k, v in self.fetch_timestamps.items()
                },
                "seen_message_ids_by_owner": by_owner,
            }
            tmp = self._fetch_state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload))
            tmp.replace(self._fetch_state_path)
        except Exception as e:
            logger.debug(f"Could not persist poll fetch state: {e}")

    # Ghost ids below this threshold are dropped without clearing cursors —
    # re-fetching a handful of messages is cheaper than re-walking a window.
    SEEN_GHOST_CURSOR_CLEAR_THRESHOLD = 50

    def _plan_owner_restamps(
        self,
        dead_owner_evidence: Dict[str, Dict[str, int]],
        live_users: Dict[str, str],
    ) -> Dict[str, str]:
        """Map orphaned owner stamps to live users, for automatic re-stamp.

        Single-tenant, MULTI-USER app: after a DB wipe/re-seed the memory
        store keeps stamps of users that no longer exist (new accounts get
        new ids). Attribution signal is the mailbox address itself — a
        mailbox owner's email appears in every one of their rows (as sender
        or recipient), so the most frequent address in an orphaned owner's
        rows identifies whose mailbox it was; a live user re-created with
        the same email inherits the rows. Users with a new email address are
        NOT auto-attributed — their fresh token triggers a full 90-day
        re-walk under their own stamp instead (owner-aware dedup means
        orphaned rows never shadow it).

        Returns {dead_owner: live_user_id}; owners left out are logged by
        the caller."""
        email_to_users: Dict[str, List[str]] = {}
        for user_id, email in live_users.items():
            if email:
                email_to_users.setdefault(str(email).lower(), []).append(
                    str(user_id)
                )
        restamp: Dict[str, str] = {}
        for owner, evidence in dead_owner_evidence.items():
            if not evidence:
                logger.error(
                    "Orphaned owner stamp %s has no address evidence to "
                    "attribute it with — rows stay hidden from scoped "
                    "search; the affected user's next full re-walk will "
                    "re-ingest them under their own stamp",
                    owner[:8],
                )
                continue
            top_email = max(evidence.items(), key=lambda kv: kv[1])[0]
            matches = email_to_users.get(top_email.lower(), [])
            if len(matches) == 1:
                restamp[owner] = matches[0]
            else:
                logger.error(
                    "Orphaned owner stamp %s (mailbox %s) matches %d live "
                    "users — not auto-attributing; reconnect/re-walk will "
                    "re-ingest under the correct stamp",
                    owner[:8],
                    top_email,
                    len(matches),
                )
        return restamp

    def _apply_owner_restamp(
        self, table: Any, restamp_map: Dict[str, str]
    ) -> int:
        mm = self.memory_manager
        with process_table_write_lock(str(mm.db_path), "atom_communications"):
            live = mm._live_table("atom_communications") or table
            return self._apply_owner_restamp_unlocked(live, restamp_map)

    def _apply_owner_restamp_unlocked(
        self, table: Any, restamp_map: Dict[str, str]
    ) -> int:
        """Re-stamp rows whose metadata.user_id is a dead user to the live
        owner mapped for it (delete + add; Lance has no in-place update).
        Callers must run this before the seen map is re-seeded so ownership
        attribution is correct. Returns the number of rows re-stamped."""
        if pa is None:
            logger.error("pyarrow unavailable — cannot auto re-stamp orphaned owner rows")
            return 0
        full = table.to_arrow()
        ids = full.column("id").to_pylist()
        mds = full.column("metadata").to_pylist()

        new_md, affected = [], []
        for i, md in enumerate(mds):
            changed = False
            if md:
                try:
                    parsed = json.loads(md) if isinstance(md, (str, bytes)) else md
                    if isinstance(parsed, dict):
                        target = restamp_map.get(str(parsed.get("user_id") or ""))
                        if target:
                            parsed["user_id"] = target
                            md = json.dumps(parsed)
                            changed = True
                except Exception:
                    pass
            new_md.append(md)
            if changed:
                affected.append(str(ids[i]))
        if not affected:
            return 0
        idx = full.schema.get_field_index("metadata")
        repaired = full.set_column(
            idx, full.schema.field(idx), pa.array(new_md, type=full.schema.field(idx).type)
        )
        affected_set = set(affected)
        subset = repaired.filter(
            pa.array([str(v) in affected_set for v in ids])
        )
        for start in range(0, len(affected), 80):
            chunk = affected[start : start + 80]
            predicate = (
                "id IN ("
                + ",".join("'" + x.replace("'", "") + "'" for x in chunk)
                + ")"
            )
            table.delete(predicate)
        table.add(subset)
        return len(affected)

    def _clear_cursors_for_app(self, app_type: str) -> int:
        """Drop every fetch cursor belonging to one app: the exact
        ``last_fetch_<app>`` key plus per-owner / continuation keys such as
        ``last_fetch_outlook_<owner>`` and ``last_fetch_outlook_resume_<owner>``.
        Returns the number of keys removed."""
        prefix = f"last_fetch_{app_type}"
        doomed = [
            k for k in self.fetch_timestamps
            if k == prefix or k.startswith(prefix + "_")
        ]
        for k in doomed:
            self.fetch_timestamps.pop(k, None)
        return len(doomed)

    def _reconcile_seen_ids_with_store(self) -> Dict[str, int]:
        """Self-heal the poll dedup map against the durable store (all apps).

        The seen-id map is a CACHE of what's in the store, never an
        authority. The state file can outlive its rows (table rebuild after
        the Aug 2026 21k-duplicate-row cleanup, the root-vs-backend
        memory-store fork, a wiped workspace) — trusting those ghost ids
        permanently blocked re-ingestion of ~5,900 fetched-but-unstored
        outlook emails (Sep 2026: 'only 50 emails ingested', the agent could
        not find threads that existed in the mailbox).

        Reconciliation: the per-app id->owner map is REPLACED with the ids
        actually in the store (owner read from metadata.user_id, "" when
        unstamped); the difference is reported per app as ghosts. When an
        app's ghost count crosses SEEN_GHOST_CURSOR_CLEAR_THRESHOLD, that
        app's cursors are cleared so only ITS window is re-walked — other
        apps' cursors are untouched. Re-seeding from store ids keeps the
        re-walk duplication-free.

        Runs at poller boot (_ensure_seen_ids_loaded) and periodically from
        the maintenance loop, so a store rebuilt even mid-process heals on
        the next cycle. Hold _seen_state_lock across the scan+apply so a
        concurrent poller add can't be dropped by a stale snapshot.
        """
        if self.memory_manager.db is None:
            self.memory_manager.initialize()
        table = self.memory_manager.connections_table
        if table is None:
            return {}
        # Projection pushdown: materialize ONLY the small columns. The
        # naive table.to_arrow() pulled content + 384-dim vectors for every
        # row — on the external drive that scanned a 5.7GB table per
        # reconcile and blocked the event loop (Sep 6, 2026: ingestion-
        # status and /api/health stalled >60s while the post-reconnect
        # backlog drained).
        rows = (
            table.search()
            .select(["id", "app_type", "metadata", "sender", "recipient"])
            .limit(None)
            .to_arrow()
            .to_pylist()
        )
        store_by_app: Dict[str, Dict[str, str]] = {}
        # Mailbox-address evidence per owner: an owner's own address appears
        # in every one of their rows (sender or recipient) — the attribution
        # signal for re-stamping orphaned owners after a world wipe/re-seed.
        owner_email_evidence: Dict[str, Dict[str, int]] = {}
        for r in rows:
            if not r.get("id"):
                continue
            app = str(r.get("app_type") or "")
            owner = ""
            md = r.get("metadata")
            if md:
                try:
                    parsed = json.loads(md) if isinstance(md, (str, bytes)) else md
                    owner = str((parsed or {}).get("user_id") or "")
                except Exception:
                    owner = ""
            store_by_app.setdefault(app, {})[str(r["id"])] = owner
            if owner:
                evidence = owner_email_evidence.setdefault(owner, {})
                for email in _extract_email_values(r.get("sender"), r.get("recipient")):
                    evidence[email] = evidence.get(email, 0) + 1

        # Owner-stamp repair: stamps belonging to users that no longer exist
        # (world wipe/re-seed with a surviving memory store) are invisible to
        # ownership-scoped search. Attribute them to the re-created account
        # by mailbox-address evidence and re-stamp BEFORE the seen map is
        # re-seeded so attribution is correct. Unattributable owners stay
        # orphaned (never shadowing anything) and the affected user's own
        # re-walk re-ingests the mail under their stamp.
        try:
            from core.database import SessionLocal
            from core.models import User

            session = SessionLocal()
            try:
                live_users = {
                    str(r[0]): (r[1] or "")
                    for r in session.query(User.id, User.email).all()
                }
            finally:
                session.close()
            stamped_owners = {
                o for id_owner in store_by_app.values() for o in id_owner.values() if o
            }
            dead_owners = {
                o for o in stamped_owners if o and o not in live_users
            }
            restamp_map: Dict[str, str] = {}
            if dead_owners:
                restamp_map = self._plan_owner_restamps(
                    {o: owner_email_evidence.get(o, {}) for o in dead_owners},
                    live_users,
                )
            if restamp_map:
                repaired = self._apply_owner_restamp(table, restamp_map)
                if repaired:
                    logger.warning(
                        "Re-stamped %d communication row(s) from orphaned "
                        "owner(s) to their re-created accounts %s — "
                        "previously hidden history is now visible to scoped "
                        "search",
                        repaired,
                        {
                            o[:8] + "->" + u[:8]
                            for o, u in restamp_map.items()
                        },
                    )
                    for id_owner in store_by_app.values():
                        for message_id, owner in id_owner.items():
                            if owner in restamp_map:
                                id_owner[message_id] = restamp_map[owner]
        except Exception as e:
            logger.debug(f"Owner-stamp reconciliation skipped: {e}")

        report: Dict[str, int] = {}
        with self._seen_state_lock:
            for app in set(self._seen_message_ids) | set(store_by_app):
                store_map = store_by_app.get(app, {})
                old_map = self._seen_message_ids.get(app, {})
                ghosts = len(set(old_map) - set(store_map))
                # Replace (not just intersect): the store is authoritative,
                # so ids the state file is missing are seeded back too —
                # a stored row must never be re-ingested by a window walk.
                self._seen_message_ids[app] = dict(store_map)
                if ghosts:
                    report[app] = ghosts
                    logger.warning(
                        f"Dropped {ghosts} seen-id ghosts for {app} with no "
                        "store row (state outlived its rows) — those messages "
                        "are eligible for re-ingestion"
                    )
                    if ghosts >= self.SEEN_GHOST_CURSOR_CLEAR_THRESHOLD:
                        cleared = self._clear_cursors_for_app(app)
                        logger.warning(
                            f"Mass seen-id loss for {app} ({ghosts} ghosts); "
                            f"cleared {cleared} poll cursor(s) — its window "
                            "will be re-walked and the lost range re-ingested"
                        )
        return report

    def _ensure_seen_ids_loaded(self) -> None:
        """One-time boot reconciliation of the dedup set with the store, so
        a fresh state file, a wiped table, or a store fork can neither
        re-add existing rows nor permanently hide fetched mail. The
        maintenance loop repeats this reconciliation periodically.

        Runs in a DAEMON THREAD: the scan touches the store synchronously
        and callers sit on the event loop (poll dedup, webhook guard). On a
        drive-hosted store mid-backlog that scan waits on the write stream
        — blocking the loop here stalled ingestion-status and /api/health
        for minutes (Sep 6, 2026). Until the scan lands, the poll runs on
        the persisted seen map + the store-level dedup guard, so no
        duplicate can slip through."""
        if self._seen_ids_loaded:
            return
        self._seen_ids_loaded = True

        def _reconcile_bg():
            try:
                report = self._reconcile_seen_ids_with_store()
                if report:
                    logger.info(f"Seen-id reconciliation report: {report}")
                    self._save_fetch_state()
            except Exception as e:
                logger.debug(f"seen-id reconciliation skipped: {e}")

        threading.Thread(
            target=_reconcile_bg, daemon=True, name="seen-id-reconcile"
        ).start()

    def _ensure_maintenance_loop(self):
        """Start the periodic LanceDB maintenance task (idempotent)."""
        if self._maintenance_task and not self._maintenance_task.done():
            return
        self._maintenance_task = asyncio.create_task(self._maintenance_loop())

    async def _maintenance_loop(self):
        """Daily optimize + old-version purge (LANCE_MAINTENANCE_INTERVAL_HOURS).
        Runs alongside the poller so table health never depends on someone
        remembering to vacuum by hand."""
        interval_hours = max(float(os.getenv("LANCE_MAINTENANCE_INTERVAL_HOURS", "24")), 1.0)
        await asyncio.sleep(600)  # let boot and the first sync settle
        while True:
            try:
                await asyncio.to_thread(self.memory_manager._maintain_tables)
            except Exception as e:
                logger.warning(f"LanceDB maintenance pass failed: {e}")
            # Periodic self-heal: the seen-id cache is re-reconciled with the
            # durable store after every maintenance pass (the pass that
            # historically preceded table data loss), so a rebuild or store
            # fork mid-process heals without waiting for a restart. Runs for
            # every polled app; only apps with ghost ids get their windows
            # re-walked. Owner-stamp repair (orphaned stamps after a world
            # wipe/re-seed) rides on the same reconciliation.
            try:
                report = await asyncio.to_thread(self._reconcile_seen_ids_with_store)
                if report:
                    logger.info(f"Seen-id reconciliation report: {report}")
                    self._save_fetch_state()
            except Exception as e:
                logger.warning(f"Seen-id reconciliation failed: {e}")
            # Periodic ATTACHMENT self-heal: a row stored before the fetch
            # carried attachments (or before OCR) stays incomplete forever
            # under store-authoritative dedup. Upsert such rows from the
            # mailbox so nobody deletes rows by hand (live 2026-09-11: the
            # Sep 9 quote's inline spec image). Bounded per pass.
            try:
                for _owner in self._outlook_token_owners():
                    await self.self_heal_missing_attachments(
                        "outlook", _owner, limit=5)
            except Exception as e:
                logger.debug(f"attachment self-heal pass skipped: {e}")
            # Periodic token rectification: tokens orphaned by a wipe/re-seed
            # are deactivated and stale-expired ones reported for reconnect.
            try:
                from core.integration_startup_reconciliation import (
                    reconcile_integration_tokens,
                )

                await asyncio.to_thread(reconcile_integration_tokens)
            except Exception as e:
                logger.warning(f"Token reconciliation failed: {e}")
            await asyncio.sleep(interval_hours * 3600)

    def configure_app(self, app_type: CommunicationAppType, config: IngestionConfig):
        """Configure ingestion for specific app"""
        config_dict = {
            **asdict(config),
            "app_type": app_type.value
        }
        self.ingestion_configs[app_type.value] = config_dict
        self.app_configs[app_type.value] = config_dict
        logger.info(f"Configured ingestion for {app_type.value}")

    def enable_webhook_ingestion(self, app_type: str, enabled: bool = True):
        """
        Enable or disable webhook-based real-time ingestion for an app.

        Args:
            app_type: App type (slack, teams, gmail, outlook)
            enabled: Whether to enable webhook ingestion
        """
        self.webhook_enabled[app_type] = enabled
        status = "enabled" if enabled else "disabled"
        logger.info(f"Webhook ingestion {status} for {app_type}")

    def is_webhook_enabled(self, app_type: str) -> bool:
        """Check if webhook ingestion is enabled for an app"""
        return self.webhook_enabled.get(app_type, False)

    def start_outlook_poller(self, polling_interval_seconds: Optional[int] = None, user_id: Optional[str] = None) -> bool:
        """
        Start the Outlook real-time polling stream (idempotent).

        Complements the Graph push webhook (SaaS/Redis/tenant path) with a
        NAT-friendly poller that works on Personal Edition without Redis or a
        public notification URL. Reads the token from IntegrationToken (the
        OAuth callback's store) via outlook_service, not the deprecated
        file-based token_storage.

        Automatic mail/attachment indexing on provider connect and restart is
        controlled by ATOM_OUTLOOK_AUTOMATIC_INGESTION. Set it to 0, false, no,
        or off to opt out: this method then returns False before touching
        active_streams or configuring embedding/real-time ingestion, while
        direct Graph reads and explicit user workflow selection remain
        available. Default (unset or any other value): existing behavior.

        Args:
            polling_interval_seconds: How often to poll Microsoft Graph for new
                mail. Defaults to ATOM_OUTLOOK_POLL_SECONDS (real-time tuning
                knob; lower it when a fast loop matters more than API quota).
            user_id: The user whose OAuth token the poller resolves. The loop
                has no request context, so the connecting user must be recorded
                here — passing None to _get_access_token returns None by design
                (no cross-user fallback) and polling would never fetch mail.

        Returns:
            True if the stream is running (or was already running); False when
            automatic ingestion is explicitly disabled or startup fails.
        """
        automatic = os.getenv("ATOM_OUTLOOK_AUTOMATIC_INGESTION", "").strip().lower()
        if automatic in {"0", "false", "no", "off"}:
            logger.info(
                "Outlook automatic ingestion disabled "
                "(ATOM_OUTLOOK_AUTOMATIC_INGESTION=%s)", automatic
            )
            return False
        if polling_interval_seconds is None:
            try:
                polling_interval_seconds = int(os.getenv("ATOM_OUTLOOK_POLL_SECONDS", "60"))
            except (TypeError, ValueError):
                polling_interval_seconds = 60
        try:
            if "outlook" in self.active_streams:
                # Poller already running — refresh the recorded owner. This is
                # ONLY the no-DB fallback seed: _fetch_outlook_messages
                # enumerates every active IntegrationToken owner each cycle
                # (via _outlook_token_owners), so a second connect never
                # stops the first mailbox being polled.
                if user_id:
                    cfg = self.app_configs.get("outlook")
                    if cfg:
                        cfg["user_id"] = user_id
                logger.info("Outlook poller already running")
                return True

            config = IngestionConfig(
                app_type=CommunicationAppType.OUTLOOK,
                enabled=True,
                real_time=True,
                batch_size=200,
                ingest_attachments=True,
                embed_content=True,
                retention_days=365,
                vector_dim=768,
                polling_interval_seconds=max(15, int(polling_interval_seconds)),
                user_id=user_id,
            )
            self.configure_app(CommunicationAppType.OUTLOOK, config)
            started = self.start_real_time_stream(CommunicationAppType.OUTLOOK.value)
            if started:
                logger.info(f"Started Outlook poller (interval={config.polling_interval_seconds}s)")
                self._ensure_maintenance_loop()
            return started
        except Exception as e:
            logger.error(f"Error starting Outlook poller: {e}")
            return False

    # Catalog integration ids -> CommunicationAppType for apps with a real
    # _fetch_new_messages implementation. Keep this in sync with that
    # dispatch; an app without a fetcher would poll forever and fetch nothing.
    POLLABLE_APPS: Dict[str, CommunicationAppType] = {
        "outlook": CommunicationAppType.OUTLOOK,
        "gmail": CommunicationAppType.GMAIL,
        "slack": CommunicationAppType.SLACK,
        "teams": CommunicationAppType.MICROSOFT_TEAMS,
        "whatsapp": CommunicationAppType.WHATSAPP,
        "discord": CommunicationAppType.DISCORD,
    }

    def start_poller(self, app_type: str, polling_interval_seconds: int = 60, user_id: Optional[str] = None) -> bool:
        """
        Start a real-time polling stream for any pollable app (idempotent).

        Generalizes start_outlook_poller: builds an IngestionConfig with
        real_time enabled, configures the app, and starts the shared
        streaming loop. The per-app token lookup happens inside each
        _fetch_*_messages implementation; apps without credentials log a
        warning and fetch nothing rather than crashing the loop.

        Args:
            app_type: Pollable app id (see POLLABLE_APPS).
            polling_interval_seconds: How often to poll the app's API.
            user_id: The user whose OAuth token the loop resolves.
        """
        try:
            enum_member = self.POLLABLE_APPS.get(app_type)
            if enum_member is None:
                logger.warning(f"No poller implementation for {app_type}")
                return False
            if app_type in self.active_streams:
                # Refresh the recorded owner — fallback-only seed; the fetch
                # loop enumerates all active token owners per cycle.
                if user_id:
                    cfg = self.app_configs.get(app_type)
                    if cfg:
                        cfg["user_id"] = user_id
                logger.info(f"{app_type} poller already running")
                return True

            config = IngestionConfig(
                app_type=enum_member,
                enabled=True,
                real_time=True,
                batch_size=200,
                ingest_attachments=True,
                embed_content=True,
                retention_days=365,
                vector_dim=768,
                polling_interval_seconds=max(30, int(polling_interval_seconds)),
                user_id=user_id,
            )
            self.configure_app(enum_member, config)
            started = self.start_real_time_stream(enum_member.value)
            if started:
                logger.info(
                    f"Started {app_type} poller (interval={config.polling_interval_seconds}s)"
                )
                self._ensure_maintenance_loop()
            return started
        except Exception as e:
            logger.error(f"Error starting {app_type} poller: {e}")
            return False

    async def _handle_webhook_message(self, message_data: Dict[str, Any]):
        """
        Handle incoming webhook message from real-time sources.

        This is called by the webhook processor when a new message arrives
        via Slack/Teams/Gmail webhooks.

        Args:
            message_data: Normalized message data from webhook
        """
        try:
            app_type = message_data.get("app_type", "")
            if not app_type:
                logger.warning("Webhook message missing app_type")
                return

            # Only process if webhook is enabled for this app
            if not self.is_webhook_enabled(app_type):
                logger.debug(f"Webhook ingestion disabled for {app_type}, skipping")
                return

            # Redelivery guard: webhook providers retry deliveries (Slack
            # re-posts on any non-200 within 3s, Graph re-notifies on
            # subscription churn), and the poll loop can't dedup these —
            # webhook ids never passed through _fetch_new_messages. Key on
            # the same id the normalizer stores; messages without a stable
            # id (the normalizer would mint a fresh timestamp id) can't be
            # deduped here and are left to the caller to make idempotent.
            message_id = str(message_data.get("id") or "")
            if message_id and self.is_message_known(
                app_type, message_id, owner=_message_owner_stamp(message_data)
            ):
                logger.debug(f"Webhook message {message_id} already ingested ({app_type})")
                return

            # Ingest the message
            logger.info(f"Processing webhook message from {app_type}")
            success = await self.ingest_message(app_type, message_data)

            if success:
                # Mark only after the store write succeeded (mark-after-
                # success contract — see _ingest_and_mark).
                if message_id:
                    self.mark_message_ingested(
                        app_type, message_id, owner=_message_owner_stamp(message_data)
                    )
                logger.info(f"Successfully ingested webhook message from {app_type}")
            else:
                logger.error(f"Failed to ingest webhook message from {app_type}")

        except Exception as e:
            logger.error(f"Error handling webhook message: {e}")

    def get_webhook_status(self) -> Dict[str, Any]:
        """
        Get webhook ingestion status for all apps.

        Returns:
            Dictionary with webhook status for each app
        """
        return {
            app_type: {
                "enabled": self.is_webhook_enabled(app_type),
                "processor_available": self.webhook_processor is not None
            }
            for app_type in ["slack", "teams", "gmail", "outlook"]
        }

    
    async def ingest_message(self, app_type: str, message_data: Dict[str, Any],
                             *, describe_images: bool = False) -> bool:
        status = await self._ingest_message_with_status(
            app_type,
            message_data,
            describe_images=describe_images,
        )
        return status in {IngestionStatus.INSERTED, IngestionStatus.DUPLICATE}

    async def _ingest_message_with_status(
        self,
        app_type: str,
        message_data: Dict[str, Any],
        *,
        describe_images: bool = False,
    ) -> IngestionStatus:
        """Ingest single message from any communication app.

        ``describe_images``: images with NO text layer get a vision DESCRIPTION
        so they still land in memory. Set by the explicit on-demand ingest
        (``ingest_email_on_demand``) where the user/agent asked for THIS
        message; the bulk poll/webhook paths leave it False so one mailbox
        sync never turns into a vision call per decorative image.
        """
        try:
            # Initialize memory manager if needed
            if self.memory_manager.db is None:
                # Use executor for potentially blocking initialize
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, self.memory_manager.initialize)

            # Raw attachment payloads (contentBytes/data) are needed for
            # binary-attachment indexing and don't survive normalization —
            # capture before, stamp results after.
            raw_attachments = [
                att for att in (message_data.get("attachments") or [])
                if isinstance(att, dict)
            ]

            # Normalize message data
            normalized_data = self._normalize_message(app_type, message_data)

            # Convert to CommunicationData
            comm_data = CommunicationData(**normalized_data)
            
            # Generate embedding if needed
            if self.ingestion_configs.get(app_type, {}).get('embed_content', False):
                comm_data.vector_embedding = self._generate_embedding(comm_data.content)
            
            # Ingest into memory (run in executor to avoid blocking)
            loop = asyncio.get_running_loop()
            store_result = await loop.run_in_executor(
                None,
                self.memory_manager.ingest_communication,
                comm_data,
            )
            status = getattr(comm_data, "_ingestion_status", None)
            if not isinstance(status, IngestionStatus):
                try:
                    status = IngestionStatus(status)
                except (TypeError, ValueError):
                    try:
                        candidate = (
                            store_result.get("status")
                            if isinstance(store_result, dict)
                            else getattr(store_result, "status", store_result)
                        )
                        status = IngestionStatus(candidate)
                    except (TypeError, ValueError):
                        status = IngestionStatus.INSERTED if store_result else IngestionStatus.ERROR

            if status == IngestionStatus.INSERTED:
                if raw_attachments:
                    try:
                        await self._ingest_binary_attachments(
                            app_type,
                            raw_attachments,
                            normalized_data,
                            describe_images=describe_images,
                        )
                    except Exception as ex:
                        logger.error(
                            "Binary attachment ingestion failed for %s: %s",
                            comm_data.id,
                            ex,
                        )
                # Trigger Knowledge Extraction asynchronously if enabled and content exists
                from core.automation_settings import get_automation_settings
                settings = get_automation_settings()

                # Backfill budget: a poll after restart can ingest hundreds of
                # never-seen OLD messages at once (cursor rollback / widened
                # window). Each one fires TWO LLM extraction pipelines; on
                # 2026-09-06 a 179-message backfill saturated the event loop
                # for 30+ minutes (every endpoint starved — the chat
                # "open in canvas" button timed out silently) and burned
                # thousands of routed-LLM calls re-deriving January threads.
                # Messages older than the budget are indexed and searchable,
                # but do not auto-fire LLM extraction.
                extraction_blocked = _extraction_age_blocked(comm_data.timestamp)
                if extraction_blocked:
                    logger.info(
                        f"Knowledge extraction skipped for {comm_data.id} "
                        f"(older than ATOM_KG_EXTRACT_MAX_AGE_DAYS budget — "
                        f"backfill indexed without LLM extraction)"
                    )

                if (settings.is_automations_enabled() and settings.is_extraction_enabled()
                        and not extraction_blocked
                        and comm_data.content and len(comm_data.content.strip()) > 20):
                    try:
                        # 1. Standard Knowledge Extraction
                        knowledge_manager = get_knowledge_ingestion()
                        # Use a background task if loop exists
                        try:
                            if loop.is_running():
                                loop.create_task(_bounded_extraction(
                                    knowledge_manager.process_document(
                                        text=comm_data.content,
                                        doc_id=comm_data.id,
                                        source=f"integration:{app_type}",
                                        user_id=comm_data.metadata.get("user_id", "default_user")
                                    )
                                ))

                                # 2. Advanced Communication Intelligence (Intent + Responses)
                                from core.communication_intelligence import (
                                    CommunicationIntelligenceService,
                                )
                                intel_service = CommunicationIntelligenceService()
                                loop.create_task(_bounded_extraction(
                                    intel_service.analyze_and_route(
                                        comm_data=asdict(comm_data),
                                        user_id=comm_data.metadata.get("user_id", "default_user")
                                    )
                                ))
                        except RuntimeError:
                            # Not in an async context with a running loop
                            pass
                    except Exception as ex:
                        logger.error(f"Error triggering knowledge extraction in ingestion pipeline: {ex}")
                elif not settings.is_automations_enabled() or not settings.is_extraction_enabled():
                    logger.info(f"Knowledge extraction skipped for {comm_data.id} (automations disabled in settings)")

                # AI trigger coordinator: ingested communications feed the same
                # auto-trigger path as webhooks and streams (on_data_ingested →
                # category classify → workspace domain hire → maturity guard).
                # Inbound + fresh messages only — backfilled old mail and
                # outbound/sent items must not fire one coordinator run (and
                # one review proposal) per message.
                if (settings.is_automations_enabled()
                        and not extraction_blocked
                        and (comm_data.direction or "inbound") == "inbound"
                        and comm_data.content and len(comm_data.content.strip()) > 20):
                    try:
                        from core.ai_trigger_coordinator import on_data_ingested

                        loop.create_task(_bounded_extraction(on_data_ingested(
                            data={"text": comm_data.content},
                            source=app_type,
                            workspace_id=self.memory_manager.workspace_id or "default",
                            user_id=comm_data.metadata.get("user_id") or "system",
                            metadata={
                                "source_app": app_type,
                                "message_id": comm_data.id,
                                "subject": comm_data.subject,
                                "sender": comm_data.sender,
                            },
                        )))
                    except Exception as ex:
                        logger.error(f"Error triggering AI coordinator in ingestion pipeline: {ex}")
            
            return status

        except Exception as e:
            logger.error(f"Error ingesting message from {app_type}: {str(e)}")
            return IngestionStatus.ERROR
    
    def start_real_time_stream(self, app_type: str):
        """Start real-time ingestion stream for app"""
        if app_type not in self.ingestion_configs:
            logger.error(f"App {app_type} not configured for ingestion")
            return False
        
        config = self.ingestion_configs[app_type]
        if not config.get('real_time', False):
            logger.info(f"Real-time ingestion not enabled for {app_type}")
            return False
        
        # Start async streaming task
        task = asyncio.create_task(self._real_time_ingestion(app_type))
        self.active_streams[app_type] = task

        # Table health applies to EVERY poller (one commit per message
        # fragments LanceDB over time), not just Outlook's.
        self._ensure_maintenance_loop()

        logger.info(f"Started real-time ingestion stream for {app_type}")
        return True
    
    async def _real_time_ingestion(self, app_type: str):
        """Async real-time ingestion for specific app"""
        config = self.app_configs.get(app_type, {})
        polling_interval = config.get('polling_interval_seconds', 30)

        logger.info(f"Starting real-time ingestion for {app_type} (polling every {polling_interval}s)")

        while True:
            try:
                # Watermark rollback point: if we fetch messages but can't
                # STORE them (external memory store offline, transient lance
                # errors), the fetch already promoted the cursors — without
                # a rollback that mail is stranded below the new watermark
                # (marked never, re-fetched never). Restoring the pre-fetch
                # cursors re-walks the window next poll; mark-after-success
                # seen-ids + the store-level dedup guard make that re-walk
                # idempotent (Sep 5, 2026 external-drive disconnect).
                cursor_backup = dict(self.fetch_timestamps)

                # Fetch new messages from the app's API
                new_messages = await self._fetch_new_messages(app_type)

                if new_messages:
                    logger.info(f"Fetched {len(new_messages)} new messages from {app_type}")
                    failed = await self._ingest_and_mark(app_type, new_messages)
                    if failed:
                        restored = self._rollback_cursors_for_app(app_type, cursor_backup)
                        logger.warning(
                            f"{failed}/{len(new_messages)} {app_type} messages not "
                            f"stored — rolled back {restored} fetch cursor(s); "
                            f"window will be re-walked next poll"
                        )

                # Land accumulated stats once per cycle (not per message)
                await asyncio.to_thread(self.memory_manager._flush_metadata)

                # Wait before next poll
                await asyncio.sleep(polling_interval)

            except Exception as e:
                logger.error(f"Error in real-time ingestion for {app_type}: {str(e)}")
                await asyncio.sleep(60)  # Wait longer on error

    def _rollback_cursors_for_app(self, app_type: str, backup: Dict[str, Any]) -> int:
        """Restore this app's fetch cursors (incl. per-owner and resume
        keys) to their pre-poll values from ``backup``. Returns how many
        keys were restored."""
        prefix = f"last_fetch_{app_type}"
        restored = 0
        for key, value in backup.items():
            if key.startswith(prefix):
                self.fetch_timestamps[key] = value
                restored += 1
        if restored:
            self._save_fetch_state()
        return restored

    def is_message_known(self, app_type: str, message_id: str, owner: str = "") -> bool:
        """True if a message id is already recorded for this app.

        The seen-id cache is reconciled against the durable store at boot and
        periodically (see _reconcile_seen_ids_with_store), so a known id
        means the row exists (or existed at the last reconciliation).
        Ingestion paths that BYPASS the poll loop — webhook handlers, the
        telegram polling worker — use this plus mark_message_ingested to get
        the same mark-after-success dedup the poller has; without it,
        provider redelivery (Slack retries on non-200, Graph subscription
        redelivery, Telegram re-poll after restart) duplicated rows.
        """
        if not message_id:
            return False
        self._ensure_seen_ids_loaded()
        with self._seen_state_lock:
            id_owner = self._seen_message_ids.get(app_type, {}).get(message_id)
        # An unstamped stored row ("") is visible to every owner; a row
        # stamped for a DIFFERENT owner is not (ownership-scoped search), so
        # it must not block this owner's ingest.
        return id_owner is not None and id_owner in ("", owner)

    def mark_message_ingested(
        self, app_type: str, message_id: str, owner: str = ""
    ) -> None:
        """Record a message id as ingested (call only after a successful
        store write — a pre-marked id that never landed in the store is
        exactly the ghost-id data-loss mode this pipeline healed from)."""
        if not message_id:
            return
        with self._seen_state_lock:
            self._seen_message_ids.setdefault(app_type, {})[message_id] = str(owner or "")

    async def _ingest_and_mark(self, app_type: str, messages: List[Dict[str, Any]]) -> int:
        """Ingest fetched messages and record their ids as seen ONLY on
        success. An id that joins the seen set before its row exists (the
        old fetch-time marking) permanently blocks the message from
        re-ingestion — ~5,900 outlook emails were lost that way before the
        store reconciliation existed; marking after success keeps a failed
        write on the retry path instead.

        Returns the FAILURE count so the poll loop can roll the fetch
        cursors back when messages didn't land (external store offline) —
        otherwise that mail sits below the promoted watermark, marked
        never and re-fetched never."""
        ingested = 0
        for message in messages:
            try:
                success = await self.ingest_message(app_type, message)
            except Exception as e:
                logger.error(f"Failed to ingest message from {app_type}: {e}")
                success = False
            if success:
                ingested += 1
                message_id = str(message.get("id") or "")
                if message_id:
                    with self._seen_state_lock:
                        self._seen_message_ids.setdefault(app_type, {})[message_id] = (
                            _message_owner_stamp(message)
                        )
            else:
                logger.warning(
                    f"Ingest failed for {app_type} message "
                    f"{message.get('id')} — will retry next poll"
                )
        if ingested < len(messages):
            logger.warning(
                f"Ingested {ingested}/{len(messages)} fetched "
                f"{app_type} messages; remainder will be retried"
            )
        self._save_fetch_state()
        return len(messages) - ingested

    def _dedup_messages(
        self, app_type: str, messages: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Re-fetch guard: drop messages already ingested under the SAME
        owner's stamp (or as unstamped rows, which ownership-scoped search
        shows to every owner). A row stamped for a DIFFERENT owner never
        blocks an ingest — search is ownership-scoped, so dead-owner rows
        are invisible and the live owner needs its own copy."""
        self._ensure_seen_ids_loaded()
        fresh: List[Dict[str, Any]] = []
        with self._seen_state_lock:
            known_for_app = self._seen_message_ids.setdefault(app_type, {})
            for message in messages:
                message_id = str(message.get("id") or "")
                if not message_id:
                    fresh.append(message)
                    continue
                stamp = _message_owner_stamp(message)
                id_owner = known_for_app.get(message_id)
                if id_owner is not None and id_owner in ("", stamp):
                    continue
                fresh.append(message)
        return fresh

    async def _fetch_new_messages(self, app_type: str) -> List[Dict[str, Any]]:
        """
        Fetch new messages from the app's API.
        This method implements app-specific polling logic.

        Args:
            app_type: The communication app type

        Returns:
            List of new message data dictionaries
        """
        # Get the last fetch timestamp for this app
        last_fetch_key = f"last_fetch_{app_type}"
        last_fetch = self.fetch_timestamps.get(last_fetch_key)

        try:
            # Fetch messages based on app type
            messages = []
            if app_type == CommunicationAppType.WHATSAPP.value:
                messages = await self._fetch_whatsapp_messages(last_fetch)
            elif app_type == CommunicationAppType.SLACK.value:
                messages = await self._fetch_slack_messages(last_fetch)
            elif app_type == CommunicationAppType.MICROSOFT_TEAMS.value or app_type == "teams":
                messages = await self._fetch_teams_messages(last_fetch)
            elif app_type == CommunicationAppType.EMAIL.value:
                messages = await self._fetch_email_messages(last_fetch)
            elif app_type == CommunicationAppType.GMAIL.value:
                messages = await self._fetch_gmail_messages(last_fetch)
            elif app_type == CommunicationAppType.OUTLOOK.value:
                messages = await self._fetch_outlook_messages(last_fetch)
            elif app_type == CommunicationAppType.DISCORD.value:
                messages = await self._fetch_discord_messages(last_fetch)
            else:
                logger.warning(f"No polling implementation for {app_type}")

            # Re-fetch guard: drop messages already ingested. A cold cursor
            # (fresh state file, wiped table, or clock overlap) used to mean
            # the newest page was re-added in full on every restart.
            #
            # IDs are NOT marked seen here — only after a successful ingest
            # (see _ingest_and_mark). Marking at fetch time permanently
            # lost any message whose ingest failed or was dropped: the id was
            # in the seen set, the row never was, and no later poll would
            # retry it (~5,900 emails lost that way before Sep 2026).
            fresh = self._dedup_messages(app_type, messages)
            if len(fresh) < len(messages):
                logger.info(
                    f"Skipped {len(messages) - len(fresh)} already-ingested "
                    f"{app_type} messages (dedup)"
                )

            # Advance the cursor to the NEWEST message fetched (not "now"):
            # a truncated walk (page cap) would otherwise skip the remainder,
            # and "now" races messages that arrive mid-walk. The dedup guard
            # absorbs any overlap re-fetch this causes. Falls back to now()
            # for sources whose payloads carry no datetime timestamp.
            newest: Optional[datetime] = None
            for message in fresh:
                ts = message.get("timestamp")
                if isinstance(ts, datetime) and (newest is None or ts > newest):
                    newest = ts
            self.fetch_timestamps[last_fetch_key] = newest or datetime.now(timezone.utc)
            self._save_fetch_state()

            return fresh

        except Exception as e:
            logger.error(f"Error fetching messages from {app_type}: {e}")
            # Note: Don't update timestamp on error, so we can retry the same time range
            return []

    async def _fetch_discord_messages(self, last_fetch: Optional[datetime]) -> List[Dict[str, Any]]:
        """
        Fetch new Discord messages via bot token (P0.4 §7 parity follow-up).

        Walks the bot's guilds -> text channels (type 0) -> channel messages,
        normalizes to comm records, and filters to messages newer than
        ``last_fetch`` when provided. Fail-closed: no bot token -> [].
        API errors degrade to [] so the polling loop keeps running.
        """
        try:
            from integrations.discord_service import DiscordService

            svc = DiscordService()
            if not svc.bot_token:
                logger.warning("No Discord bot token found for Discord polling")
                return []

            all_messages: List[Dict[str, Any]] = []
            guilds = await svc.get_user_guilds()
            for guild in guilds:
                channels = await svc.get_guild_channels(guild.get("id", ""))
                for channel in channels:
                    # type 0 = guild text channel
                    if channel.get("type") != 0:
                        continue
                    raw = await svc.get_channel_messages(channel.get("id", ""))
                    for msg in raw:
                        try:
                            ts_raw = msg.get("timestamp")
                            ts = (
                                datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                                if isinstance(ts_raw, str) else None
                            )
                            if last_fetch is not None and ts is not None and ts <= last_fetch:
                                continue
                            author = msg.get("author") or {}
                            all_messages.append({
                                "id": msg.get("id", ""),
                                "content": msg.get("content", ""),
                                "author": author.get("username", ""),
                                "channel_id": channel.get("id", ""),
                                "channel_name": channel.get("name", ""),
                                "guild_id": guild.get("id", ""),
                                "timestamp": ts_raw or datetime.now(timezone.utc).isoformat(),
                                "direction": "inbound",
                                "source_app": "discord",
                                # Discord carries attachment metadata inline
                                # (filename, url, content_type, size).
                                "attachments": msg.get("attachments", []),
                            })
                        except Exception as msg_err:
                            logger.warning(f"Failed to normalize Discord message: {msg_err}")

            logger.info(f"Fetched {len(all_messages)} new messages from Discord")

            # Attachment ingestion: download text-like files (public CDN
            # URLs, budgeted) so their text layer gets indexed.
            if all_messages and self._attachments_enabled("discord"):
                await self._expand_discord_attachments(all_messages)

            return all_messages
        except Exception as e:
            logger.error(f"Error fetching messages from Discord: {e}")
            return []

    async def _fetch_whatsapp_messages(self, last_fetch: Optional[datetime]) -> List[Dict[str, Any]]:
        """
        Fetch new WhatsApp messages via Business API or webhook buffer.

        For production, this should use the WhatsApp Business API for polling
        or integrate with a webhook receiver that buffers messages.
        """
        try:
            from integrations.atom_whatsapp_integration import atom_whatsapp_integration

            messages = await atom_whatsapp_integration.get_messages(
                since=last_fetch,
                limit=100
            )
            return messages
        except ImportError:
            logger.warning("WhatsApp integration service not available")
            return []
        except Exception as e:
            logger.error(f"Error fetching WhatsApp messages: {e}")
            return []

    async def _fetch_slack_messages(self, last_fetch: Optional[datetime]) -> List[Dict[str, Any]]:
        """
        Fetch new Slack messages via Slack API.

        Uses the AsyncWebClient from slack_sdk to fetch message history.
        Implements cursor-based pagination and handles rate limiting.

        Requires:
        - SLACK_BOT_TOKEN environment variable
        - channels:history OAuth scope
        - Configured monitored_channels in app config
        """
        try:
            import os
            from slack_sdk.errors import SlackApiError
            from slack_sdk.web.async_client import AsyncWebClient

            bot_token = os.getenv("SLACK_BOT_TOKEN")
            if not bot_token:
                logger.warning("SLACK_BOT_TOKEN not configured for Slack polling")
                return []

            # Get list of channels to monitor
            config = self.app_configs.get(CommunicationAppType.SLACK.value, {})
            channels = config.get("monitored_channels", [])

            if not channels:
                logger.info("No Slack channels configured for monitoring")
                return []

            # Calculate oldest timestamp
            oldest_ts = None
            if last_fetch:
                oldest_ts = str(last_fetch.timestamp())
                logger.debug(f"Fetching Slack messages since {oldest_ts}")
            else:
                logger.debug("Fetching recent Slack messages (no timestamp provided)")

            all_messages = []
            client = AsyncWebClient(token=bot_token)

            # Fetch messages from each channel
            for channel_id in channels:
                try:
                    logger.debug(f"Fetching messages from Slack channel {channel_id}")

                    # Fetch conversations history with pagination
                    cursor = None
                    messages_count = 0

                    while True:
                        # API call to fetch messages
                        response = await client.conversations_history(
                            channel=channel_id,
                            oldest=oldest_ts,
                            limit=100,  # Max messages per request
                            cursor=cursor,
                            inclusive=False  # Exclude the message with oldest_ts
                        )

                        if not response.get("ok"):
                            error_msg = response.get("error", "Unknown error")
                            logger.error(f"Slack API error for channel {channel_id}: {error_msg}")
                            break

                        messages = response.get("messages", [])
                        if not messages:
                            logger.debug(f"No more messages in channel {channel_id}")
                            break

                        # Process and normalize messages
                        for msg in messages:
                            # Skip messages from bots (unless configured to include)
                            msg_type = msg.get("type", "")
                            subtype = msg.get("subtype", "")
                            bot_id = msg.get("bot_id", "")

                            if msg_type != "message":
                                continue

                            # Skip bot messages unless configured
                            if bot_id and not config.get("include_bot_messages", False):
                                continue

                            # Skip message changed/deleted events
                            if subtype in ["message_changed", "message_deleted"]:
                                continue

                            # Normalize message
                            normalized_msg = {
                                "id": msg.get("ts"),  # Use timestamp as ID
                                "app_type": CommunicationAppType.SLACK.value,
                                "timestamp": datetime.fromtimestamp(float(msg.get("ts")), tz=timezone.utc),
                                "direction": "inbound",
                                "sender": msg.get("user", "UNKNOWN"),
                                "recipient": channel_id,  # Channel ID
                                "subject": None,  # Slack messages don't have subjects
                                "content": msg.get("text", ""),
                                "attachments": msg.get("files", []),
                                "metadata": {
                                    "channel_id": channel_id,
                                    "channel_name": await self._get_channel_name(client, channel_id),
                                    "thread_ts": msg.get("thread_ts"),
                                    "parent_user_id": msg.get("parent_user_id"),
                                    "subtype": subtype,
                                    "reactions": msg.get("reactions", []),
                                    "slack_metadata": msg
                                },
                                "status": "active",
                                "priority": "normal",
                                "tags": []
                            }

                            all_messages.append(normalized_msg)
                            messages_count += 1

                        # Check for pagination
                        cursor = response.get("response_metadata", {}).get("next_cursor")
                        if not cursor:
                            logger.debug(f"Fetched {messages_count} messages from channel {channel_id}")
                            break

                        # Rate limiting: small delay between pagination requests
                        await asyncio.sleep(0.5)

                    logger.info(f"Successfully fetched {messages_count} messages from Slack channel {channel_id}")

                except SlackApiError as e:
                    if e.response.get("error") == "ratelimited":
                        # Handle rate limiting
                        retry_after = int(e.response.headers.get("Retry-After", 60))
                        logger.warning(f"Slack API rate limited. Retry after {retry_after}s")
                        # Don't block other channels, just skip this one for now
                        continue
                    else:
                        logger.error(f"Slack API error for channel {channel_id}: {e}")
                        continue

                except Exception as e:
                    logger.error(f"Error fetching from Slack channel {channel_id}: {e}")
                    continue

            # Close the client
            await client.close()

            # Sort by timestamp (oldest first)
            all_messages.sort(key=lambda m: m["timestamp"])

            # Attachment ingestion: download text-like files (budgeted) so
            # the shared normalizer can extract their text layer.
            if all_messages and bot_token and self._attachments_enabled("slack"):
                await self._expand_slack_attachments(bot_token, all_messages)

            logger.info(f"Total Slack messages fetched: {len(all_messages)}")
            return all_messages

        except ImportError:
            logger.error("slack_sdk not available. Install with: pip install slack_sdk")
            return []
        except Exception as e:
            logger.error(f"Failed to fetch Slack messages: {e}")
            return []

    async def _get_channel_name(self, client, channel_id: str) -> Optional[str]:
        """Get channel name from channel ID"""
        try:
            response = await client.conversations_info(channel=channel_id)
            if response.get("ok"):
                return response.get("channel", {}).get("name")
        except Exception as e:
            logger.debug(f"Could not get channel name for {channel_id}: {e}")
        return None

    async def _fetch_teams_messages(self, last_fetch: Optional[datetime]) -> List[Dict[str, Any]]:
        """
        Fetch new Microsoft Teams messages via Microsoft Graph API.

        Fetches from:
        - 1:1 chats
        - Group chats
        - Channel messages (from joined teams)

        Requires Microsoft Teams OAuth access token with Chat.Read, ChannelMessage.Read.All scopes.
        """
        try:
            from core.token_storage import token_storage

            token_data = token_storage.get_token("microsoft")
            if not token_data:
                logger.warning("No Microsoft OAuth token found for Teams polling")
                return []

            access_token = token_data.get("access_token")
            headers = {"Authorization": f"Bearer {access_token}"}

            all_messages = []
            newest = None

            async with httpx.AsyncClient(timeout=30.0) as client:
                # 1. Fetch 1:1 and group chats
                all_messages.extend(await self._fetch_teams_chat_messages(client, headers, last_fetch))

                # 2. Fetch channel messages from teams
                all_messages.extend(await self._fetch_teams_channel_messages(client, headers, last_fetch))

                # Sort by timestamp
                all_messages.sort(key=lambda m: m.get("timestamp", datetime.min))

                logger.info(f"Fetched {len(all_messages)} total messages from Microsoft Teams")
                return all_messages

        except ImportError:
            logger.warning("token_storage module not available for Teams polling")
            return []
        except Exception as e:
            logger.error(f"Error fetching Teams messages: {e}")
            return []

    async def _fetch_teams_chat_messages(
        self,
        client: httpx.AsyncClient,
        headers: Dict[str, str],
        last_fetch: Optional[datetime]
    ) -> List[Dict[str, Any]]:
        """Fetch messages from Teams chats (1:1 and group chats)"""
        all_messages = []

        try:
            # Get all chats
            chats_response = await client.get(
                "https://graph.microsoft.com/v1.0/me/chats",
                headers=headers
            )

            if chats_response.status_code != 200:
                logger.warning(f"Failed to fetch Teams chats: {chats_response.status_code}")
                return []

            chats = chats_response.json().get("value", [])
            logger.debug(f"Found {len(chats)} Teams chats")

            for chat in chats:
                chat_id = chat.get("id")
                if not chat_id:
                    continue

                # Build filter for messages since last fetch
                filter_str = None
                if last_fetch:
                    filter_str = f"createdDateTime gt {last_fetch.isoformat()}"

                # Get messages from each chat
                params = {"$top": 50}  # Reduced batch size for better performance
                if filter_str:
                    params["$filter"] = filter_str

                try:
                    msgs_response = await client.get(
                        f"https://graph.microsoft.com/v1.0/me/chats/{chat_id}/messages",
                        headers=headers,
                        params=params
                    )

                    if msgs_response.status_code == 200:
                        messages = msgs_response.json().get("value", [])

                        # Normalize messages
                        for msg in messages:
                            # Extract sender info
                            from_user = msg.get("from", {}).get("user", {})
                            sender_display_name = from_user.get("displayName", "UNKNOWN")
                            sender_email = from_user.get("email", "")

                            # Extract content (handle different formats)
                            body_content = msg.get("body", {})
                            content = body_content.get("content", "")
                            content_type = body_content.get("contentType", "text")

                            # Handle Adaptive Cards
                            attachments = msg.get("attachments", [])
                            adaptive_card_data = None
                            for attachment in attachments:
                                if attachment.get("contentType") == "application/vnd.microsoft.card.adaptive":
                                    adaptive_card_data = attachment.get("content", {})

                            normalized_msg = {
                                "id": msg.get("id"),
                                "app_type": CommunicationAppType.MICROSOFT_TEAMS.value,
                                "timestamp": datetime.fromisoformat(
                                    msg.get("createdDateTime", datetime.now().isoformat())
                                ).replace(tzinfo=None),
                                "direction": "inbound",
                                "sender": sender_display_name,
                                "sender_email": sender_email,
                                "recipient": chat_id,
                                "subject": msg.get("subject"),
                                "content": content,
                                "content_type": content_type,
                                "attachments": attachments,
                                "metadata": {
                                    "chat_id": chat_id,
                                    "chat_type": chat.get("chatType"),
                                    "chat_title": chat.get("topic"),
                                    "web_url": msg.get("webUrl"),
                                    "message_type": msg.get("messageType"),
                                    "created_datetime": msg.get("createdDateTime"),
                                    "last_modified_datetime": msg.get("lastModifiedDateTime"),
                                    "adaptive_card": adaptive_card_data,
                                    "teams_metadata": msg
                                },
                                "status": "active",
                                "priority": "normal",
                                "tags": ["teams", "chat"]
                            }
                            all_messages.append(normalized_msg)

                    elif msgs_response.status_code == 429:
                        # Rate limited - wait and retry
                        retry_after = int(msgs_response.headers.get("Retry-After", 30))
                        logger.warning(f"Teams API rate limited, waiting {retry_after}s")
                        await asyncio.sleep(retry_after)

                except Exception as e:
                    logger.error(f"Error fetching messages from chat {chat_id}: {e}")
                    continue

        except Exception as e:
            logger.error(f"Error in _fetch_teams_chat_messages: {e}")

        return all_messages

    async def _fetch_teams_channel_messages(
        self,
        client: httpx.AsyncClient,
        headers: Dict[str, str],
        last_fetch: Optional[datetime]
    ) -> List[Dict[str, Any]]:
        """Fetch messages from Teams channels (requires ChannelMessage.Read.All permission)"""
        all_messages = []

        try:
            # Get joined teams
            teams_response = await client.get(
                "https://graph.microsoft.com/v1.0/me/joinedTeams",
                headers=headers
            )

            if teams_response.status_code != 200:
                logger.debug(f"Could not fetch Teams (may need ChannelMessage.Read.All permission): {teams_response.status_code}")
                return []

            teams = teams_response.json().get("value", [])
            logger.debug(f"Found {len(teams)} joined Teams")

            for team in teams:
                team_id = team.get("id")
                team_name = team.get("displayName", "Unknown Team")

                if not team_id:
                    continue

                # Get channels for this team
                channels_response = await client.get(
                    f"https://graph.microsoft.com/v1.0/teams/{team_id}/channels",
                    headers=headers
                )

                if channels_response.status_code != 200:
                    logger.debug(f"Could not fetch channels for team {team_id}")
                    continue

                channels = channels_response.json().get("value", [])

                for channel in channels:
                    channel_id = channel.get("id")
                    channel_name = channel.get("displayName", "General")

                    if not channel_id:
                        continue

                    # Build filter for messages since last fetch
                    filter_str = None
                    if last_fetch:
                        filter_str = f"createdDateTime gt {last_fetch.isoformat()}"

                    # Get messages from channel
                    params = {"$top": 50}
                    if filter_str:
                        params["$filter"] = filter_str

                    try:
                        msgs_response = await client.get(
                            f"https://graph.microsoft.com/v1.0/teams/{team_id}/channels/{channel_id}/messages",
                            headers=headers,
                            params=params
                        )

                        if msgs_response.status_code == 200:
                            messages = msgs_response.json().get("value", [])

                            for msg in messages:
                                from_user = msg.get("from", {}).get("user", {})
                                sender_display_name = from_user.get("displayName", "UNKNOWN")
                                sender_email = from_user.get("email", "")

                                body_content = msg.get("body", {})
                                content = body_content.get("content", "")
                                content_type = body_content.get("contentType", "text")

                                attachments = msg.get("attachments", [])

                                normalized_msg = {
                                    "id": msg.get("id"),
                                    "app_type": CommunicationAppType.MICROSOFT_TEAMS.value,
                                    "timestamp": datetime.fromisoformat(
                                        msg.get("createdDateTime", datetime.now().isoformat())
                                    ).replace(tzinfo=None),
                                    "direction": "inbound",
                                    "sender": sender_display_name,
                                    "sender_email": sender_email,
                                    "recipient": f"{team_name}/{channel_name}",
                                    "subject": msg.get("subject"),
                                    "content": content,
                                    "content_type": content_type,
                                    "attachments": attachments,
                                    "metadata": {
                                        "team_id": team_id,
                                        "team_name": team_name,
                                        "channel_id": channel_id,
                                        "channel_name": channel_name,
                                        "web_url": msg.get("webUrl"),
                                        "message_type": msg.get("messageType"),
                                        "reply_to_id": msg.get("replyToId"),
                                        "created_datetime": msg.get("createdDateTime"),
                                        "last_modified_datetime": msg.get("lastModifiedDateTime"),
                                        "teams_metadata": msg
                                    },
                                    "status": "active",
                                    "priority": "normal",
                                    "tags": ["teams", "channel"]
                                }
                                all_messages.append(normalized_msg)

                        elif msgs_response.status_code == 429:
                            # Rate limited
                            retry_after = int(msgs_response.headers.get("Retry-After", 30))
                            logger.warning(f"Teams channel API rate limited, waiting {retry_after}s")
                            await asyncio.sleep(retry_after)

                    except Exception as e:
                        logger.error(f"Error fetching messages from channel {channel_id}: {e}")
                        continue

        except Exception as e:
            logger.error(f"Error in _fetch_teams_channel_messages: {e}")

        return all_messages

    async def _fetch_email_messages(self, last_fetch: Optional[datetime]) -> List[Dict[str, Any]]:
        """Fetch new email messages via IMAP"""
        try:
            import email
            from email.header import decode_header
            import imaplib

            imap_server = os.getenv("IMAP_SERVER")
            imap_user = os.getenv("IMAP_USER")
            imap_password = os.getenv("IMAP_PASSWORD")

            if not all([imap_server, imap_user, imap_password]):
                logger.warning("IMAP credentials not configured - set IMAP_SERVER, IMAP_USER, IMAP_PASSWORD")
                return []

            # Run IMAP operations in executor to avoid blocking
            loop = asyncio.get_running_loop()
            messages = await loop.run_in_executor(None, self._fetch_imap_messages, imap_server, imap_user, imap_password, last_fetch)

            return messages

        except Exception as e:
            logger.error(f"Error fetching email via IMAP: {e}")
            return []

    def _fetch_imap_messages(self, imap_server: str, imap_user: str, imap_password: str, last_fetch: Optional[datetime]) -> List[Dict[str, Any]]:
        """Synchronous IMAP fetching - runs in executor"""
        try:
            import email
            from email.header import decode_header
            import imaplib

            # Connect to IMAP server
            mail = imaplib.IMAP4_SSL(imap_server)
            mail.login(imap_user, imap_password)
            mail.select("INBOX")

            # Search for new messages. IMAP SINCE is date-granular; the
            # initial sync uses the user-configurable history window
            # (default 3 months) instead of "since 1970".
            if last_fetch:
                since_date = last_fetch.strftime("%d-%b-%Y")
            else:
                history_days = 90
                try:
                    from core.automation_settings import get_automation_settings

                    history_days = get_automation_settings().get_initial_sync_days("email")
                except Exception:
                    pass
                since_date = (datetime.now() - timedelta(days=history_days)).strftime("%d-%b-%Y")
                logger.info(f"IMAP initial sync: fetching {history_days} days of history")
            status, messages = mail.search(None, f'(SINCE "{since_date}")')

            messages_data = []

            if status == "OK":
                for msg_id in messages[0].split()[-100:]:  # Limit to last 100 messages
                    _, msg_data = mail.fetch(msg_id, "(RFC822)")

                    for response_part in msg_data:
                        if isinstance(response_part, tuple):
                            msg = email.message_from_bytes(response_part[1])

                            # Decode subject
                            subject = msg.get("Subject", "")
                            if subject:
                                decoded_parts = decode_header(subject)
                                subject = ""
                                for content, encoding in decoded_parts:
                                    if isinstance(content, bytes):
                                        subject += content.decode(encoding or "utf-8", errors="ignore")
                                    else:
                                        subject += content

                            # Get email body
                            body = ""
                            if msg.is_multipart():
                                for part in msg.walk():
                                    content_type = part.get_content_type()
                                    content_disposition = str(part.get("Content-Disposition", ""))

                                    if content_type == "text/plain" and "attachment" not in content_disposition:
                                        try:
                                            body = part.get_payload(decode=True).decode("utf-8", errors="ignore")
                                            break
                                        except Exception as e:
                                            pass
                            else:
                                try:
                                    body = msg.get_payload(decode=True).decode("utf-8", errors="ignore")
                                except Exception as e:
                                    body = msg.get_payload()

                            # Extract attachments
                            attachments = []
                            for part in msg.walk():
                                if part.get_filename():
                                    attachments.append({
                                        "filename": part.get_filename(),
                                        "size": part.get("Content-Length"),
                                        "content_type": part.get_content_type()
                                    })

                            messages_data.append({
                                "id": msg_id.decode(),
                                "app_type": CommunicationAppType.EMAIL.value,
                                "timestamp": datetime.fromtimestamp(email.utils.mktime_tz(email.utils.parsedate_tz(msg.get("Date")))),
                                "direction": "inbound",
                                "sender": msg.get("From"),
                                "recipient": msg.get("To"),
                                "subject": subject,
                                "content": body,
                                "attachments": attachments,
                                "metadata": {
                                    "message_id": msg.get("Message-ID"),
                                    "thread_id": msg.get("Thread-Index"),
                                    "email_metadata": {
                                        "cc": msg.get("CC"),
                                        "reply_to": msg.get("Reply-To"),
                                        "in_reply_to": msg.get("In-Reply-To")
                                    }
                                },
                                "status": "active",
                                "priority": "normal",
                                "tags": []
                            })

            mail.close()
            mail.logout()

            logger.info(f"Fetched {len(messages_data)} messages via IMAP")
            return messages_data

        except Exception as e:
            logger.error(f"IMAP fetch error: {e}")
            return []

    async def _fetch_gmail_messages(self, last_fetch: Optional[datetime]) -> List[Dict[str, Any]]:
        """
        Fetch new Gmail messages via Gmail API.

        Requires Gmail OAuth access token with gmail.readonly scope.
        Supports incremental fetching and proper message normalization.
        """
        try:
            import asyncio

            from integrations.gmail_service import GmailService

            gmail_service = GmailService()

            # Check if authenticated
            if not gmail_service.service:
                # Try to authenticate
                try:
                    gmail_service._authenticate()
                except Exception as e:
                    logger.warning(f"Gmail authentication failed: {e}")
                    return []

            if not gmail_service.service:
                logger.warning("Gmail service not available after authentication attempt")
                return []

            # Build query for fetching. Incremental polls use after:<cursor>;
            # the initial sync ingests a user-configurable history window
            # (default 3 months) instead of only the newest page.
            if last_fetch:
                date_str = last_fetch.strftime("%Y/%m/%d")
                query = f"after:{date_str}"
            else:
                history_days = 90
                try:
                    from core.automation_settings import get_automation_settings

                    history_days = get_automation_settings().get_initial_sync_days("gmail")
                except Exception:
                    pass
                since = datetime.now() - timedelta(days=history_days)
                query = f"after:{since.strftime('%Y/%m/%d')}"
                logger.info(f"Gmail initial sync: fetching {history_days} days of history")

            # Run in executor to avoid blocking
            loop = get_event_loop()
            messages = await loop.run_in_executor(
                None,
                lambda: gmail_service.get_messages(query=query, max_results=100)
            )

            # Attachment ingestion: Gmail metadata responses never carry the
            # bytes — fetch them per attachment (budgeted, text-like only).
            if messages and self._attachments_enabled("gmail"):
                await self._expand_gmail_attachments(gmail_service, messages)

            # Normalize to unified message format
            normalized_messages = []
            for msg in messages:
                normalized_msg = self._normalize_gmail_service_message(msg)
                if normalized_msg is not None:
                    normalized_messages.append(normalized_msg)

            logger.info(f"Fetched {len(normalized_messages)} messages from Gmail")
            return normalized_messages

        except ImportError:
            logger.warning("Gmail service not available")
            return []
        except Exception as e:
            logger.error(f"Error fetching Gmail messages: {e}")
            return []

    def _normalize_gmail_service_message(
        self, msg: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """One GmailService message dict → the normalized poller shape.
        Shared by the Gmail poll walk and the on-demand single-message
        ingest so both paths land identical rows. Returns None on a
        malformed message (logged)."""
        try:
            # Received time: Date header / internalDate / timestamp
            timestamp = parse_message_timestamp(msg)

            # Extract sender name and email
            sender = msg.get("sender", "")
            sender_name = sender
            sender_email = sender

            # Parse email from "Name <email@domain.com>" format
            if "<" in sender and ">" in sender:
                parts = sender.rsplit("<", 1)
                sender_name = parts[0].strip()
                sender_email = parts[1].rstrip(">")
            elif "@" in sender:
                sender_email = sender
                sender_name = sender.split("@")[0]

            # Extract recipients
            recipient = msg.get("recipient", "")
            recipients_list = recipient.split(",") if recipient else []

            # Parse attachments — keep data (base64) so the shared
            # normalizer can extract the text layer; it strips the
            # raw bytes before storage.
            attachments_data = msg.get("attachments", [])
            attachments = []
            for att in attachments_data:
                attachments.append({
                    "id": att.get("id"),
                    "filename": att.get("filename"),
                    "size": att.get("size"),
                    "content_type": att.get("contentType"),
                    "data": att.get("data"),
                })

            normalized_msg = {
                "id": msg.get("id"),
                "app_type": CommunicationAppType.GMAIL.value,
                "timestamp": timestamp,
                "direction": "inbound",
                "sender": sender_name,
                "sender_email": sender_email,
                "recipient": recipient,
                "subject": msg.get("subject", ""),
                "content": msg.get("body", ""),
                "content_type": msg.get("body_content_type", "text"),
                "attachments": attachments,
                "metadata": {
                    "thread_id": msg.get("threadId"),
                    "label_ids": msg.get("labelIds", []),
                    "snippet": msg.get("snippet", ""),
                    "history_id": msg.get("historyId"),
                    "internal_date": msg.get("internalDate"),
                    "size_estimate": msg.get("sizeEstimate"),
                    "gmail_metadata": msg
                },
                "status": "active",
                "priority": "high" if "IMPORTANT" in msg.get("labelIds", []) else "normal",
                "tags": ["gmail"] + msg.get("labelIds", [])
            }
            return normalized_msg
        except Exception as e:
            logger.error(f"Error normalizing Gmail message {msg.get('id')}: {e}")
            return None

    # Graph calls budgeted per fetched page of messages: one
    # /attachments request per message flagged hasAttachments.
    ATTACHMENT_EXPAND_BUDGET_PER_PAGE = 20

    def _outlook_attachments_enabled(self) -> bool:
        """Attachment expansion is gated on IngestionConfig.ingest_attachments."""
        try:
            return bool(
                (self.ingestion_configs.get("outlook") or {}).get(
                    "ingest_attachments", True
                )
            )
        except Exception:
            return True

    def _attachments_enabled(self, app_type: str) -> bool:
        try:
            return bool(
                (self.ingestion_configs.get(app_type) or {}).get(
                    "ingest_attachments", True
                )
            )
        except Exception:
            return True

    async def _download_text_attachments(
        self,
        messages: List[Dict[str, Any]],
        attachment_key: str,
        url_field: str,
        headers: Optional[Dict[str, str]] = None,
        data_field: str = "contentBytes",
    ) -> None:
        """Download text-like attachment files so their text can be indexed.

        Shared by Slack (`url_private_download`, bearer token) and Discord
        (public CDN `url`). Budget-capped per fetch cycle; only text-like
        formats are fetched — binaries get no text layer, so the bytes
        wouldn't be usable. Mutates messages in place; failures never fail
        the fetch.
        """
        if not messages:
            return
        budget = self.ATTACHMENT_EXPAND_BUDGET_PER_PAGE
        try:
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                for msg in messages:
                    if budget <= 0:
                        return
                    for att in msg.get(attachment_key, []) or []:
                        if budget <= 0:
                            return
                        url = att.get(url_field)
                        if not url or att.get(data_field):
                            continue
                        if not _attachment_text_like(att):
                            continue
                        try:
                            response = await client.get(url, headers=headers)
                            if response.status_code == 200 and response.content:
                                att[data_field] = base64.b64encode(
                                    response.content
                                ).decode()
                                budget -= 1
                            else:
                                logger.debug(
                                    f"Attachment download {url} returned {response.status_code}"
                                )
                        except Exception as e:
                            logger.debug(f"Attachment download failed for {url}: {e}")
        except Exception as e:
            logger.debug(f"Attachment download pass failed: {e}")

    async def _expand_slack_attachments(
        self, bot_token: str, messages: List[Dict[str, Any]]
    ) -> None:
        """Download text-like Slack files (url_private_download needs the bot token)."""
        await self._download_text_attachments(
            messages,
            attachment_key="attachments",
            url_field="url_private_download",
            headers={"Authorization": f"Bearer {bot_token}"},
        )

    async def _expand_discord_attachments(
        self, messages: List[Dict[str, Any]]
    ) -> None:
        """Download text-like Discord attachments (public CDN URLs, no auth)."""
        await self._download_text_attachments(
            messages,
            attachment_key="attachments",
            url_field="url",
        )

    async def _expand_gmail_attachments(
        self, gmail_service: Any, messages: List[Dict[str, Any]]
    ) -> None:
        """Fetch Gmail attachment data for messages that have attachments.

        Gmail list/get responses carry attachment metadata only; the bytes
        need one attachments.get call each. Budget-capped per fetch cycle,
        and only text-like attachments are fetched (binary formats get no
        text layer, so the bytes wouldn't be usable). Blocking Google API
        calls run in an executor. Mutates messages in place; failures never
        fail the fetch.
        """
        budget = self.ATTACHMENT_EXPAND_BUDGET_PER_PAGE
        loop = asyncio.get_running_loop()
        for msg in messages:
            if budget <= 0:
                return
            for att in msg.get("attachments", []) or []:
                if budget <= 0:
                    return
                attachment_id = att.get("attachmentId") or att.get("id")
                message_id = msg.get("id")
                if not attachment_id or not message_id or att.get("data"):
                    continue
                if not _attachment_text_like(att):
                    continue
                try:
                    content = await loop.run_in_executor(
                        None,
                        lambda mid=message_id, aid=attachment_id: (
                            gmail_service.get_attachment_content(mid, aid)
                        ),
                    )
                except Exception as e:
                    logger.debug(
                        f"Gmail attachment fetch failed for {message_id}/{attachment_id}: {e}"
                    )
                    continue
                if isinstance(content, (bytes, bytearray)):
                    att["data"] = base64.b64encode(content).decode()
                    budget -= 1
        # Second pass: binary attachments (pdf/docx/…). Their bytes feed the
        # documents memory index (see _ingest_binary_attachments), which the
        # text-only expansion above skipped by design. Remaining page budget
        # applies — text layers always had priority.
        if os.getenv("ENABLE_EMAIL_ATTACHMENT_MEMORY_INDEX", "true").lower() == "false":
            return
        for msg in messages:
            if budget <= 0:
                return
            for att in msg.get("attachments", []) or []:
                if budget <= 0:
                    return
                attachment_id = att.get("attachmentId") or att.get("id")
                message_id = msg.get("id")
                if not attachment_id or not message_id or att.get("data"):
                    continue
                if not _binary_extension(att.get("filename") or att.get("name") or ""):
                    continue
                try:
                    content = await loop.run_in_executor(
                        None,
                        lambda mid=message_id, aid=attachment_id: (
                            gmail_service.get_attachment_content(mid, aid)
                        ),
                    )
                except Exception as e:
                    logger.debug(
                        f"Gmail attachment fetch failed for {message_id}/{attachment_id}: {e}"
                    )
                    continue
                if isinstance(content, (bytes, bytearray)):
                    att["data"] = base64.b64encode(content).decode()
                    budget -= 1

    async def _expand_outlook_attachments(
        self,
        client: "httpx.AsyncClient",
        headers: Dict[str, str],
        messages: List[Dict[str, Any]],
    ) -> None:
        """Attach the attachments collection to messages flagged hasAttachments.

        Mutates `messages` in place. Budget-capped per page so a mailbox full
        of attachments can't turn one poll into hundreds of Graph calls;
        429s honor Retry-After once, then give up on that message. Failures
        never fail the fetch — the message still ingests, minus attachments.
        """
        budget = self.ATTACHMENT_EXPAND_BUDGET_PER_PAGE
        graph_base = os.getenv(
            "MICROSOFT_GRAPH_BASE_URL",
            "https://graph.microsoft.com/v1.0",
        ).rstrip("/")
        # No $select: Graph rejects selecting contentBytes (400) — the
        # unqualified collection GET is what returns it.
        for msg in messages:
            if budget <= 0:
                return
            if not msg.get("hasAttachments") or not msg.get("id"):
                continue
            try:
                response = await client.get(
                    f"{graph_base}/me/messages/{msg['id']}/attachments",
                    headers=headers,
                )
                if response.status_code == 429 and budget > 1:
                    retry_after = int(response.headers.get("Retry-After", 5))
                    await asyncio.sleep(retry_after)
                    response = await client.get(
                        f"{graph_base}/me/messages/{msg['id']}/attachments",
                        headers=headers,
                    )
                if response.status_code == 200:
                    msg["attachments"] = response.json().get("value", [])
                    budget -= 1
                else:
                    logger.debug(
                        f"Attachment fetch for message {msg.get('id')} "
                        f"returned {response.status_code}"
                    )
            except Exception as e:
                logger.debug(f"Attachment fetch failed for {msg.get('id')}: {e}")

    def _outlook_token_owners(self) -> List[str]:
        """Every user with an active outlook/microsoft OAuth grant — the poller
        must fetch EACH connected mailbox, not just the most recent connect.

        Fails soft: on DB errors (or no grants) it falls back to the user
        recorded at connect time (config user_id), so the single-operator
        default still works.
        """
        owners: List[str] = []
        try:
            from core.database import get_db_session
            from core.models import IntegrationToken

            with get_db_session() as db:
                rows = (
                    db.query(IntegrationToken.user_id)
                    .filter(
                        IntegrationToken.provider.in_(["outlook", "microsoft"]),
                        IntegrationToken.status == "active",
                    )
                    .distinct()
                    .all()
                )
            owners = [r[0] for r in rows if r[0]]
        except Exception as e:
            logger.warning(f"Outlook token-owner lookup failed: {e}")
        if not owners:
            cfg_user = (self.app_configs.get(CommunicationAppType.OUTLOOK.value) or {}).get("user_id")
            if cfg_user:
                owners = [cfg_user]
        return owners

    async def _fetch_outlook_head_for_owner(
        self, owner: str, head_cursor: Optional[datetime], max_pages: int = 3,
    ) -> tuple:
        """Newest-first HEAD pass: the recent window, independent of backfill.

        The backfill walk covers ``(cursor, resume]``; while the cursor is
        ancient, that window structurally CANNOT contain recent mail, so
        September mail was never even fetched (live 2026-09-11) — more pages
        in a June window is still a June window. This pass always fetches the
        newest mail since ``head_cursor`` with NO upper bound, so recency lands
        every poll no matter how far behind history is.

        Returns (messages, newest_timestamp)."""
        try:
            from integrations.outlook_service import outlook_service

            access_token = await outlook_service._get_access_token(user_id=owner)
            if not access_token:
                return [], None
            headers = {"Authorization": f"Bearer {access_token}"}
            graph_base = os.getenv(
                "MICROSOFT_GRAPH_BASE_URL", "https://graph.microsoft.com/v1.0"
            ).rstrip("/")
            params = {
                "$top": 50,
                "$orderBy": "receivedDateTime desc",
                "$filter": (
                    "receivedDateTime gt "
                    + _format_graph_timestamp(_outlook_head_since(head_cursor))
                ),
            }
            messages: List[Dict[str, Any]] = []
            newest: Optional[datetime] = None
            next_link = None
            pages = 0
            async with httpx.AsyncClient(timeout=30.0) as client:
                while pages < max_pages:
                    response = (
                        await client.get(next_link, headers=headers)
                        if next_link
                        else await client.get(
                            f"{graph_base}/me/messages",
                            headers=headers, params=params)
                    )
                    if response.status_code == 429:
                        await asyncio.sleep(
                            int(response.headers.get("Retry-After", 15)))
                        continue
                    if response.status_code != 200:
                        logger.warning(
                            f"Outlook head pass HTTP {response.status_code} "
                            f"for user {owner}")
                        break
                    data = response.json()
                    for raw in data.get("value", []):
                        normalized = self._normalize_outlook_graph_message(
                            raw, owner)
                        if not normalized:
                            continue
                        messages.append(normalized)
                        ts = normalized.get("timestamp")
                        if isinstance(ts, datetime) and (newest is None or ts > newest):
                            newest = ts
                    pages += 1
                    next_link = data.get("@odata.nextLink")
                    if not next_link:
                        break
            if messages:
                logger.info(
                    f"Outlook head pass: {len(messages)} recent message(s) "
                    f"for user {owner} (backfill independent)")
            return messages, newest
        except Exception as e:  # noqa: BLE001 — head pass is additive
            logger.debug(f"Outlook head pass skipped for user {owner}: {e}")
            return [], None

    async def _fetch_outlook_messages(self, last_fetch: Optional[datetime]) -> List[Dict[str, Any]]:
        """Fetch new Outlook mail for EVERY connected user (per-user cursors).

        The poller is a background loop with no request context; the
        single-owner config user_id is only a fallback. Each active
        outlook/microsoft grant is polled with its own cursor, so connecting a
        second account never stops polling the first. The loop-level
        ``last_fetch`` argument is intentionally IGNORED here: an owner
        without its own cursor starts from scratch (initial-sync window), it
        must never inherit another mailbox's watermark.
        """
        owners = self._outlook_token_owners()
        if not owners:
            logger.warning("No Microsoft OAuth token found for Outlook polling (IntegrationToken)")
            return []
        all_messages: List[Dict[str, Any]] = []
        for owner in owners:
            cursor_key = f"last_fetch_outlook_{owner}"
            resume_key = f"last_fetch_outlook_resume_{owner}"
            # Per-owner cursor ONLY. A first-time owner must start from None
            # (its own initial-sync window walk) — falling back to the global
            # `last_fetch_outlook` key would inherit another mailbox's
            # watermark and permanently skip this owner's older mail.
            owner_cursor = self.fetch_timestamps.get(cursor_key)
            # Optional continuation upper bound: when a previous walk hit the
            # page cap, the remaining range (cursor, resume] is walked to
            # completion BEFORE the cursor is promoted (see the fetch method).
            resume_max = self.fetch_timestamps.get(resume_key)
            # HEAD pass FIRST: the newest mail must land every poll no matter
            # how far behind the backfill walk is (see the method docstring).
            head_key = f"last_fetch_outlook_head_{owner}"
            head_messages, head_newest = await self._fetch_outlook_head_for_owner(
                owner, self.fetch_timestamps.get(head_key)
            )
            if head_newest is not None:
                self.fetch_timestamps[head_key] = head_newest
            if head_messages:
                all_messages.extend(head_messages)
            messages, new_cursor, new_resume = await self._fetch_outlook_for_owner(
                owner, owner_cursor, resume_max
            )
            if messages:
                logger.info(f"Fetched {len(messages)} Outlook messages for user {owner}")
            all_messages.extend(messages)
            # Advance the per-owner cursor ONLY when the page walk progressed
            # cleanly to a proven boundary (natural end or a drained
            # continuation). A None cursor means hold: the window is retried
            # next poll and the seen-id dedup set (_seen_message_ids) drops
            # the re-fetched messages.
            if new_cursor is not None:
                self.fetch_timestamps[cursor_key] = new_cursor
            else:
                logger.warning(
                    f"Outlook poll incomplete for user {owner} — cursor held at "
                    f"{owner_cursor}, window will be retried next poll"
                )
            # Continuation bookkeeping: a fresh bound narrows the remaining
            # range; None after a walk that had one means the range drained
            # and the cursor was promoted past it.
            if new_resume is not None:
                self.fetch_timestamps[resume_key] = new_resume
            elif resume_max is not None:
                self.fetch_timestamps.pop(resume_key, None)
        self._save_fetch_state()
        return all_messages

    async def _fetch_outlook_for_owner(
        self, owner: str, last_fetch: Optional[datetime],
        resume_max: Optional[datetime] = None,
    ) -> tuple:
        """Fetch + normalize one user's new Outlook mail via Microsoft Graph.

        Returns (messages, new_cursor, new_resume). The pair implements a
        two-sided window so a truncated walk can never skip mail:

        - ``last_fetch`` is the low watermark (exclusive: ``gt``); the walk
          covers ``(last_fetch, resume_max]`` where ``resume_max`` (inclusive:
          ``le``) is a continuation bound left by a previous truncated walk.
        - Natural end: the window drained, so the cursor promotes — to
          ``resume_max`` when draining a continuation, else to the newest
          message seen (or now() on an empty window) — and the bound clears
          (new_resume=None).
        - Page-cap truncation: the low watermark HOLDS (new_cursor=None) and
          the bound narrows to the oldest consumed timestamp (new_resume).
          With the deterministic newest-first $orderBy, everything strictly
          newer than that bound is consumed, so the next poll walks exactly
          the unconsumed remainder ``(last_fetch, min_seen]`` — older pages
          stay reachable instead of falling below the next ``gt`` filter.
        - Failure: both hold (None cursor, unchanged bound) and the window
          is retried; the poll's seen-id set deduplicates re-fetched mail.

        ``order_untrusted`` (a Graph backend rejecting filter+orderBy) falls
        back to hold-on-truncation: no watermark is persisted without a
        provable page order.

        Token source: the user's own IntegrationToken (encrypted,
        OAuth-callback populated) via outlook_service; the legacy file-based
        token_storage is NOT populated by the current OAuth flow. Passing
        user_id=None would make _get_access_token return None by design (no
        cross-user fallback), so polling would never fetch mail.
        """
        try:
            from integrations.outlook_service import outlook_service

            access_token = await outlook_service._get_access_token(user_id=owner)
            if not access_token:
                logger.warning(f"No Microsoft OAuth token found for Outlook polling (user {owner})")
                # Keep any continuation bound unchanged — the caller must not
                # mistake a fetch failure for a drained window.
                return [], None, resume_max

            headers = {"Authorization": f"Bearer {access_token}"}

            all_messages = []
            newest = None
            # Oldest receivedDateTime consumed so far. With a deterministic
            # newest-first order this is the exact boundary of consumed pages,
            # so a truncated walk can pin its continuation bound here.
            min_seen: Optional[datetime] = None
            new_cursor: Optional[datetime] = None
            new_resume: Optional[datetime] = None

            async with httpx.AsyncClient(timeout=30.0) as client:
                # Build filter for messages since last fetch
                params = {"$top": 50}
                # Deterministic newest-first paging. Without it the walk's
                # page order is unspecified, so NO timestamp watermark is
                # safe to persist past a truncated walk (unconsumed mail
                # could sit on either side of the watermark). Graph supports
                # filter+orderBy on receivedDateTime for messages; if a
                # backend rejects the combination we retry unsorted and hold
                # cursors on truncation instead (order_untrusted).
                order_trusted = True
                params["$orderBy"] = "receivedDateTime desc"
                # Attachments ride the row (inline images must reach OCR).
                # Dropped automatically if this backend rejects the combo.
                params["$expand"] = "attachments"
                max_fetches = _outlook_fetch_page_budget(last_fetch)
                if last_fetch:
                    # Graph OData requires UTC 'Z' format — a bare isoformat()
                    # (no timezone marker) returns 400 InvalidFilter, which
                    # silently broke every incremental poll after the first.
                    ts = _format_graph_timestamp(last_fetch)
                    params["$filter"] = f"receivedDateTime gt {ts}"
                else:
                    # Initial sync: ingest a user-configurable history window
                    # (default 3 months) instead of only the newest page.
                    try:
                        from core.automation_settings import get_automation_settings

                        history_days = get_automation_settings().get_initial_sync_days("outlook")
                    except Exception:
                        history_days = 90
                    since = (datetime.now(timezone.utc) - timedelta(days=history_days))
                    ts = _format_graph_timestamp(since)
                    params["$filter"] = f"receivedDateTime ge {ts}"
                    # Enough pages to walk the window in one pass; if it
                    # truncates, the continuation bound pins the consumed
                    # boundary and the next poll walks the remainder.
                    max_fetches = 40
                    logger.info(
                        f"Outlook initial sync: fetching {history_days} days of history"
                    )
                if resume_max:
                    # Two-sided continuation window (C, resume_max]: exactly
                    # the range a previous truncated walk left unconsumed.
                    params["$filter"] = (
                        f"{params.get('$filter')} and receivedDateTime le "
                        f"{_format_graph_timestamp(resume_max)}"
                    )

                # Pagination support
                next_link = None
                fetch_count = 0

                while fetch_count < max_fetches:
                    try:
                        if next_link:
                            response = await client.get(next_link, headers=headers)
                        else:
                            graph_base = os.getenv(
                                "MICROSOFT_GRAPH_BASE_URL",
                                "https://graph.microsoft.com/v1.0",
                            ).rstrip("/")
                            response = await client.get(
                                f"{graph_base}/me/messages",
                                headers=headers,
                                params=params
                            )
                            if response.status_code == 400 and "$orderBy" in params:
                                # This Graph backend rejects the
                                # filter+orderBy combination — retry unsorted
                                # and stop trusting page order for watermark
                                # purposes (truncations will HOLD).
                                params = {
                                    k: v for k, v in params.items()
                                    if k != "$orderBy"
                                }
                                order_trusted = False
                                # $expand can also be part of the rejection
                                # (some backends disallow $expand with
                                # $filter) — drop it here too rather than
                                # failing the whole walk over attachments.
                                params.pop("$expand", None)
                                response = await client.get(
                                    f"{graph_base}/me/messages",
                                    headers=headers,
                                    params=params,
                                )

                        if response.status_code == 429:
                            # Rate limited
                            retry_after = int(response.headers.get("Retry-After", 30))
                            logger.warning(f"Outlook API rate limited, waiting {retry_after}s")
                            await asyncio.sleep(retry_after)
                            continue

                        elif response.status_code != 200:
                            logger.error(f"Failed to fetch Outlook messages: {response.status_code}")
                            new_cursor = None
                            new_resume = resume_max
                            break

                        data = response.json()
                        messages = data.get("value", [])

                        # Attachment ingestion: the list endpoint never
                        # returns the attachments collection — fetch it
                        # per-message for anything with attachments, so the
                        # normalizer sees names + contentBytes.
                        if self._outlook_attachments_enabled():
                            await self._expand_outlook_attachments(
                                client, headers, messages
                            )

                        # Normalize messages
                        for msg in messages:
                            normalized_msg = self._normalize_outlook_graph_message(
                                msg, owner
                            )
                            if normalized_msg is None:
                                continue
                            all_messages.append(normalized_msg)
                            timestamp = normalized_msg.get("timestamp")
                            if newest is None or timestamp > newest:
                                newest = timestamp
                            if min_seen is None or timestamp < min_seen:
                                min_seen = timestamp

                        # Check for next page
                        next_link = data.get("@odata.nextLink")
                        if not next_link:
                            # Natural end: the window drained, so the cursor
                            # promotes to a proven boundary — the continuation
                            # bound when draining one, else the newest message
                            # seen (or now() on an empty window, so polls
                            # don't re-walk an empty window forever).
                            new_cursor = resume_max or newest or datetime.now(timezone.utc)
                            new_resume = None
                            break

                        fetch_count += 1

                    except Exception as e:
                        logger.error(f"Error fetching Outlook messages page: {e}")
                        new_cursor = None
                        new_resume = resume_max
                        break

                # Page cap hit with more pages pending: truncated, not failed.
                # Hold the low watermark and narrow the continuation bound to
                # the oldest consumed timestamp — the next poll walks exactly
                # the unconsumed remainder (C, min_seen] instead of re-reading
                # consumed pages or skipping below them. Without a trusted
                # page order, or with zero messages consumed, hold everything.
                if next_link and new_cursor is None and fetch_count >= max_fetches:
                    if order_trusted and min_seen is not None:
                        new_cursor = None
                        new_resume = min_seen
                    else:
                        # Untrusted page order: no provable boundary — hold
                        # the current bound unchanged.
                        new_resume = resume_max

            if new_cursor is None:
                logger.warning(
                    f"Outlook page walk incomplete for user {owner} — cursor held, "
                    "remaining window will be retried next poll"
                )
            logger.info(f"Fetched {len(all_messages)} messages from Outlook (user {owner})")
            return all_messages, new_cursor, new_resume

        except ImportError:
            logger.warning("token_storage module not available for Outlook polling")
            return [], None, resume_max
        except Exception as e:
            logger.error(f"Error fetching Outlook messages (user {owner}): {e}")
            return [], None, resume_max

    def _normalize_outlook_graph_message(
        self, msg: Dict[str, Any], owner: str
    ) -> Optional[Dict[str, Any]]:
        """One raw Graph message (attachments collection attached) → the
        normalized poller shape. Shared by the poll walk and the on-demand
        single-message ingest (ingest_email_on_demand) so both paths land
        identical rows. Returns None on a malformed message (logged)."""
        try:
            # Parse timestamp
            received_datetime = msg.get("receivedDateTime")
            if received_datetime:
                timestamp = _coerce_utc_ts(received_datetime)
                if timestamp is None:
                    timestamp = datetime.now(timezone.utc)
            else:
                timestamp = datetime.now(timezone.utc)

            # Extract sender
            from_data = msg.get("from", {})
            sender_email = from_data.get("emailAddress", {}).get("address", "UNKNOWN")
            sender_name = from_data.get("emailAddress", {}).get("name", sender_email)

            # Extract recipients
            to_recipients = msg.get("toRecipients", [])
            recipients_list = [
                recipient.get("emailAddress", {}).get("address", "")
                for recipient in to_recipients
            ]
            recipient = ", ".join(filter(None, recipients_list))

            # Extract body content (prefer HTML, fallback to text)
            body_data = msg.get("body", {})
            body_content = body_data.get("content", "")
            body_type = body_data.get("contentType", "text")

            # Parse attachments — keep contentBytes so the
            # email normalizer can extract the text layer;
            # it strips the raw bytes before storage.
            attachments_data = msg.get("attachments", [])
            attachments = []
            for att in attachments_data:
                attachments.append({
                    "id": att.get("id"),
                    "name": att.get("name"),
                    "size": att.get("size"),
                    "content_type": att.get("contentType"),
                    "is_inline": att.get("isInline", False),
                    "contentBytes": att.get("contentBytes"),
                })

            normalized_msg = {
                "id": msg.get("id"),
                "app_type": CommunicationAppType.OUTLOOK.value,
                "timestamp": timestamp,
                "direction": "inbound",
                "sender": sender_name,
                "sender_email": sender_email,
                "recipient": recipient,
                "subject": msg.get("subject", ""),
                "content": body_content,
                "content_type": body_type,
                "attachments": attachments,
                "metadata": {
                    # Mailbox owner: knowledge extraction and
                    # communication intelligence scope what
                    # they learn to this account via
                    # metadata["user_id"] (the normalizer
                    # hoists it to the top level).
                    "user_id": owner,
                    "conversation_id": msg.get("conversationId"),
                    "parent_folder_id": msg.get("parentFolderId"),
                    "importance": msg.get("importance"),
                    "is_read": msg.get("isRead"),
                    "is_draft": msg.get("isRead", False),
                    "flag": msg.get("flag"),
                    "web_link": msg.get("webLink"),
                    "outlook_metadata": msg
                },
                "status": "read" if msg.get("isRead") else "unread",
                "priority": "high" if msg.get("importance") == "High" else "normal",
                "tags": ["outlook"]
            }

            # Add category tags if present
            categories = msg.get("categories", [])
            if categories:
                normalized_msg["tags"].extend(categories)
            return normalized_msg
        except Exception as e:
            logger.error(f"Error normalizing Outlook message {msg.get('id')}: {e}")
            return None

    async def _fetch_outlook_message_by_id(
        self, owner: str, message_id: str
    ) -> Optional[Dict[str, Any]]:
        """Fetch ONE raw Graph message with its attachments collection for
        the on-demand ingest path. Same auth contract as the poll walk: the
        owner's own IntegrationToken via outlook_service (user_id=None would
        return None by design — no cross-user fallback). $expand=attachments
        is the single-message equivalent of _expand_outlook_attachments."""
        from integrations.outlook_service import outlook_service

        access_token = await outlook_service._get_access_token(user_id=owner)
        if not access_token:
            logger.warning(
                f"On-demand outlook ingest: no Microsoft OAuth token for user {owner}"
            )
            return None
        graph_base = os.getenv(
            "MICROSOFT_GRAPH_BASE_URL",
            "https://graph.microsoft.com/v1.0",
        ).rstrip("/")
        headers = {"Authorization": f"Bearer {access_token}"}
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{graph_base}/me/messages/{message_id}",
                    headers=headers,
                    params={"$expand": "attachments"},
                )
                if response.status_code != 200:
                    logger.error(
                        f"On-demand outlook fetch {message_id} returned "
                        f"{response.status_code}"
                    )
                    return None
                return response.json()
        except Exception as e:
            logger.error(f"On-demand outlook fetch {message_id} failed: {e}")
            return None

    async def _fetch_and_normalize_gmail_message(
        self, message_id: str
    ) -> Optional[Dict[str, Any]]:
        """Fetch ONE Gmail message with attachments expanded → the poller's
        normalized shape (same service/auth contract as _fetch_gmail_messages)."""
        from integrations.gmail_service import GmailService

        gmail_service = GmailService()
        if not gmail_service.service:
            try:
                gmail_service._authenticate()
            except Exception as e:
                logger.warning(f"On-demand gmail ingest: auth failed: {e}")
                return None
        if not gmail_service.service:
            logger.warning("Gmail service not available for on-demand ingest")
            return None
        loop = get_event_loop()
        msg = await loop.run_in_executor(
            None, lambda: gmail_service.get_message(message_id)
        )
        if not msg:
            return None
        if msg.get("attachments") and self._attachments_enabled("gmail"):
            await self._expand_gmail_attachments(gmail_service, [msg])
        return self._normalize_gmail_service_message(msg)

    def _drop_stored_message(self, app_type: str, message_id: str) -> int:
        """Delete one stored row by id — the replace half of an upsert.

        Best-effort and bounded (a single id); never raises."""
        try:
            mm = self.memory_manager
            if mm.db is None:
                mm.initialize()
            table = mm.connections_table
            if table is None:
                return 0
            safe_id = str(message_id).replace("'", "''")
            with process_table_write_lock(str(mm.db_path), "atom_communications"):
                table = mm._live_table("atom_communications") or table
                table.delete(f"id = '{safe_id}'")
            return 1
        except Exception as e:  # noqa: BLE001
            logger.debug(f"drop stored message skipped: {e}")
            return 0

    async def self_heal_missing_attachments(
        self, provider: str = "outlook", owner: str = "", limit: int = 25,
    ) -> Dict[str, Any]:
        """Re-ingest stored messages whose attachments never landed.

        A row stored before the fetch carried attachments (or before OCR
        existed) stays incomplete forever under store-authoritative dedup —
        there was no app path to refresh it (live 2026-09-11: the Sep 9 quote
        stored with ``attachments: []``, so its inline spec image was invisible
        to every local tool). This pass finds such rows and upserts them via
        ``ingest_email_on_demand(..., refresh=True)`` — fully automated, no
        operator deleting rows by hand.

        ``owner`` must be the mailbox-owning user id (the fetch uses only that
        user's token). Never raises; returns counts."""
        app_type = (provider or "outlook").strip().lower()
        healed = failed = 0
        try:
            mm = self.memory_manager
            if mm.db is None:
                mm.initialize()
            table = mm.connections_table
            if table is None:
                return {"status": "no_store", "healed": 0, "failed": 0}
            rows = (
                table.search()
                .select(["id", "app_type", "attachments"])
                .limit(None)
                .to_arrow()
                .to_pylist()
            )
            empty = {"", "[]", "null", "None"}
            candidates = [
                r for r in rows
                if str(r.get("app_type") or "") == app_type
                and str(r.get("attachments") or "[]") in empty
                and r.get("id")
            ][: max(1, int(limit))]
            for r in candidates:
                res = await self.ingest_email_on_demand(
                    app_type, owner, str(r["id"]), refresh=True)
                if (res or {}).get("status") == "ingested":
                    healed += 1
                else:
                    failed += 1
        except Exception as e:  # noqa: BLE001 — maintenance never raises
            logger.debug(f"attachment self-heal skipped: {e}")
        if healed or failed:
            logger.info(
                f"attachment self-heal: healed={healed} failed={failed} "
                f"app={app_type}")
        return {"status": "ok", "healed": healed, "failed": failed}

    async def ingest_email_on_demand(
        self, provider: str, owner: str, message_id: str, refresh: bool = False
    ) -> Dict[str, Any]:
        """On-demand ingest of ONE mailbox email (body + attachments) — the
        agent tool path for "ingest this email". Bypasses the poll loop, so
        it follows the webhook-handler contract: is_message_known
        short-circuit, mark-after-success (mark_message_ingested), and the
        store-level dedup guard behind that. The message dict is built by
        the SAME per-provider normalizers the poller uses, so on-demand and
        polled rows are identical (and dedupe against each other).

        ``refresh=True`` turns this into an UPSERT: an already-stored message
        is re-fetched and its row REPLACED, so a row stored before a capability
        existed heals itself instead of being refused by the seen-id
        short-circuit. Live 2026-09-11: the Sep 9 quote row was stored with
        ``attachments: []`` (the poll path did not ``$expand`` them) and could
        never gain its inline spec image — repairing it needed a manual
        delete + seen-id clear. Self-heal calls this with ``refresh=True``;
        no operator ever deletes rows by hand.

        provider: "outlook" | "gmail". owner: mailbox-owning user id — the
        fetch uses ONLY that user's token (no cross-user fallback).

        Returns {"status": "ingested"|"already_ingested"|"error", ...}.
        Never raises.
        """
        provider = (provider or "").strip().lower()
        if provider in ("microsoft", "graph"):
            provider = CommunicationAppType.OUTLOOK.value
        app_type = provider
        if app_type not in (CommunicationAppType.OUTLOOK.value, CommunicationAppType.GMAIL.value):
            return {
                "status": "error",
                "reason": f"unsupported provider: {provider!r}",
                "message_id": message_id,
            }
        message_id = str(message_id or "").strip()
        owner = str(owner or "")
        if not message_id:
            return {"status": "error", "reason": "message_id is required", "app_type": app_type}

        try:
            if self.is_message_known(app_type, message_id, owner):
                if not refresh:
                    return {
                        "status": "already_ingested",
                        "app_type": app_type,
                        "message_id": message_id,
                    }
                # UPSERT: drop the stale row and its dedup stamp so the ingest
                # below re-adds a complete row (attachments included).
                self._drop_stored_message(app_type, message_id)
                with self._seen_state_lock:
                    self._seen_message_ids.get(app_type, {}).pop(message_id, None)

            if app_type == CommunicationAppType.OUTLOOK.value:
                raw = await self._fetch_outlook_message_by_id(owner, message_id)
                if raw is None:
                    return {
                        "status": "error",
                        "reason": "message_not_found_or_unreachable",
                        "app_type": app_type,
                        "message_id": message_id,
                    }
                normalized = self._normalize_outlook_graph_message(raw, owner)
            else:
                normalized = await self._fetch_and_normalize_gmail_message(message_id)
                if normalized is None:
                    return {
                        "status": "error",
                        "reason": "message_not_found_or_unreachable",
                        "app_type": app_type,
                        "message_id": message_id,
                    }
            if normalized is None:
                return {
                    "status": "error",
                    "reason": "message_normalization_failed",
                    "app_type": app_type,
                    "message_id": message_id,
                }

            if hasattr(self, "memory_manager"):
                status = await self._ingest_message_with_status(
                    app_type, normalized, describe_images=True
                )
            else:
                success = await self.ingest_message(
                    app_type, normalized, describe_images=True
                )
                status = IngestionStatus.INSERTED if success else IngestionStatus.ERROR
            if status == IngestionStatus.ERROR:
                return {
                    "status": "error",
                    "reason": "store_write_failed",
                    "app_type": app_type,
                    "message_id": message_id,
                }
            self.mark_message_ingested(
                app_type, message_id, _message_owner_stamp(normalized)
            )
            try:
                self._save_fetch_state()
            except Exception as e:
                logger.debug(f"On-demand ingest: fetch-state save skipped: {e}")
            return {
                "status": "already_ingested" if status == IngestionStatus.DUPLICATE else "ingested",
                "app_type": app_type,
                "message_id": message_id,
                "subject": normalized.get("subject") or "",
                "attachments": len(normalized.get("attachments") or []),
            }
        except Exception as e:
            logger.error(f"On-demand ingest failed for {provider}:{message_id}: {e}")
            return {
                "status": "error",
                "reason": str(e),
                "app_type": app_type,
                "message_id": message_id,
            }

    
    def _index_attachments(
        self, content: str, attachments: List[Dict[str, Any]]
    ) -> tuple:
        """Fold attachment metadata + extracted text into the record content.

        Returns (content, cleaned_attachments). The cleaned list never keeps
        raw `contentBytes` (base64 bloat in the LanceDB JSON column) — the
        extracted text lives once, in `content`, where FTS/embeddings index
        it. Names and metadata are kept for every attachment, text layer or
        not, so binary files (pdf, images) are still findable by name.
        """
        sections: List[str] = []
        cleaned: List[Dict[str, Any]] = []
        for att in attachments:
            if not isinstance(att, dict):
                continue
            att = dict(att)
            text = _extract_attachment_text(att)
            # Raw payload bytes never persist — the extracted text lives
            # once, in `content`.
            att.pop("contentBytes", None)
            att.pop("data", None)
            ctype = (
                _attachment_field(att, "contentType", "content_type", "mimetype") or ""
            ).lower()
            content_val = att.get("content")
            if (
                ctype != "reference"
                and content_val
                and not str(content_val).lower().startswith(("http://", "https://"))
            ):
                # Teams inline file attachments: base64 payload.
                att.pop("content", None)
            att["extracted_text"] = bool(text)
            cleaned.append(att)
            label = (
                _attachment_field(att, "name", "filename") or att.get("id") or "attachment"
            )
            meta = " / ".join(
                filter(
                    None,
                    [
                        _attachment_field(
                            att, "contentType", "content_type", "mimetype", "mime_type"
                        ),
                        f"{att.get('size')} bytes" if att.get("size") else None,
                    ],
                )
            )
            section = f"- {label}" + (f" ({meta})" if meta else "")
            if text:
                section += f"\n{text}"
            sections.append(section)
        if not sections:
            return content, cleaned
        header = "--- Attachments ---"
        appended = header + "\n" + "\n".join(sections)
        return ((content + "\n\n" + appended) if content else appended), cleaned

    def _binary_memory_ingest_enabled(self) -> bool:
        return os.getenv("ENABLE_EMAIL_ATTACHMENT_MEMORY_INDEX", "true").lower() != "false"

    async def _ingest_binary_attachments(
        self,
        app_type: str,
        raw_attachments: List[Dict[str, Any]],
        normalized: Dict[str, Any],
        describe_images: bool = False,
    ) -> None:
        """Give binary attachments (pdf/docx/xlsx/images…) a real text layer in
        the documents memory index via core.email_attachment_ingestion.

        Images are OCR'd (local engine → vision LLM), including images pasted
        inline in the body; signature/logo/tracking images are filtered inside
        the shared ingestion module. Budget-capped per message with real file
        attachments served before inline images; failures never fail the
        message ingest — the attachment stays metadata-only in the comms row.
        Requires raw bytes in the payload: the Outlook poller expands
        attachments inline, but the Graph webhook path fetches messages
        without attachment content, so binary files arriving on that channel
        are picked up by on-demand (canvas/agent) ingestion instead.
        """
        if not self._binary_memory_ingest_enabled():
            return
        if ingest_email_attachment_bytes is None or max_attachments_per_message is None:
            return
        provider = {"outlook": "outlook", "google": "gmail", "gmail": "gmail"}.get(
            app_type, app_type
        )
        cap = max(0, max_attachments_per_message())
        meta = normalized.get("metadata") or {}
        user_id = meta.get("user_id") or "default_user"
        received_at = normalized.get("timestamp")
        # Real file attachments consume the per-message budget before inline
        # body images — a signature strip must never crowd out the invoice.
        # ``sorted`` is stable, so order within each group is preserved.
        ordered = sorted(
            raw_attachments,
            key=lambda a: 1 if a.get("isInline", a.get("is_inline", False)) else 0,
        )
        for att in ordered:
            if cap <= 0:
                return
            inline = bool(att.get("isInline", att.get("is_inline", False)))
            content_type = (
                _attachment_field(att, "contentType", "content_type", "mimetype") or ""
            )
            filename = _attachment_field(att, "name", "filename") or ""
            # Inline eligibility: images only. Other inline parts are body
            # markup (or reference attachments) and stay metadata-only.
            if inline and not _is_image_attachment(filename, content_type):
                continue
            if not filename and inline:
                # Some inline parts arrive nameless; the MIME type still routes.
                filename = f"inline_image.{_image_extension_for(content_type)}"
            if not _binary_extension(filename, content_type):
                continue
            data = att.get("contentBytes") or att.get("data")
            if not data:
                continue
            try:
                raw = base64.b64decode(data, validate=False)
            except Exception:
                try:
                    raw = base64.urlsafe_b64decode(data + "===")
                except Exception:
                    continue
            if not raw:
                continue
            attachment_id = att.get("id") or att.get("attachmentId")
            message_id = att.get("message_id") or normalized.get("id")
            if not attachment_id or not message_id:
                continue
            cap -= 1
            result = await ingest_email_attachment_bytes(
                provider=provider,
                message_id=str(message_id),
                attachment_id=str(attachment_id),
                filename=filename,
                content=raw,
                content_type=content_type,
                size=att.get("size") or len(raw),
                user_id=user_id,
                email_subject=normalized.get("subject") or "",
                email_from=normalized.get("sender") or "",
                email_received_at=(
                    received_at.isoformat()
                    if isinstance(received_at, datetime)
                    else str(received_at or "")
                ),
                inline=inline,
                # Explicit on-demand ingest only: textless images (product
                # photos, inlined machine pictures) become a vision description
                # instead of dying as no_text. The poller path never sets this.
                describe_images=bool(describe_images),
            )
            for cleaned in normalized.get("attachments") or []:
                if not isinstance(cleaned, dict):
                    continue
                cleaned_id = cleaned.get("id") or cleaned.get("attachmentId")
                if cleaned_id and str(cleaned_id) == str(attachment_id):
                    cleaned["ingestion"] = {
                        "status": result.get("status"),
                        "doc_id": result.get("doc_id"),
                    }
                    break

    def _normalize_message(self, app_type: str, message_data: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize message data from different apps to unified format,
        stamped with actor provenance (metadata.actor_type / actor_id)."""
        normalized = self._normalize_message_impl(app_type, message_data)

        # Attachment ingestion, for every app: index attachment names into
        # the record content (so binary files are findable by name) plus the
        # extracted text layer for text-like ones (FTS/embeddings). Gated on
        # the app's IngestionConfig.ingest_attachments; raw payload bytes
        # (contentBytes/data/content) are stripped from stored metadata.
        attachments = normalized.get("attachments") or []
        if attachments and bool(
            (self.ingestion_configs.get(app_type) or {}).get(
                "ingest_attachments", True
            )
        ):
            content, cleaned = self._index_attachments(
                normalized.get("content") or "", attachments
            )
            normalized["content"] = content
            normalized["attachments"] = cleaned

        try:
            actor_type, actor_id = derive_actor(message_data)
            meta = normalized.get("metadata")
            if isinstance(meta, dict):
                meta.setdefault("actor_type", actor_type)
                meta.setdefault("actor_id", actor_id)
            else:
                normalized["metadata"] = {"actor_type": actor_type, "actor_id": actor_id}
        except Exception as e:
            logger.debug(f"actor provenance stamping skipped: {e}")
        return normalized

    def _normalize_message_impl(self, app_type: str, message_data: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize message data from different apps to unified format"""
        
        # WhatsApp normalization
        if app_type == CommunicationAppType.WHATSAPP.value:
            return {
                "id": message_data.get("id", f"wa_{datetime.now().isoformat()}"),
                "app_type": app_type,
                "timestamp": datetime.fromisoformat(message_data.get("timestamp", datetime.now().isoformat())),
                "direction": message_data.get("direction", "inbound"),
                "sender": message_data.get("from"),
                "recipient": message_data.get("to"),
                "subject": None,
                # Field-name fallback: the Meta/WhatsApp transformer emits
                # `text` (ingestion_pipeline.py:3321), while some pollers and
                # older payloads use `content`/`body`. Without the fallback,
                # messages were stored with EMPTY content (and meaningless
                # embeddings) — the same bug class that hit Telegram.
                "content": (
                    message_data.get("content")
                    or message_data.get("text")
                    or message_data.get("body")
                    or ""
                ),
                "attachments": message_data.get("attachments", []),
                "metadata": {
                    "message_type": message_data.get("message_type", "text"),
                    "status": message_data.get("status", "delivered"),
                    "whatsapp_metadata": message_data.get("metadata", {})
                },
                "status": "active",
                "priority": "normal",
                "tags": message_data.get("tags", [])
            }
        
        # Email normalization
        elif app_type in [CommunicationAppType.EMAIL.value, CommunicationAppType.GMAIL.value, CommunicationAppType.OUTLOOK.value]:
            # Field-name fallbacks: the Outlook poller (_fetch_outlook_messages)
            # emits sender/sender_email/recipient/content/timestamp/direction,
            # while other email sources use from/to/body/date. Without the
            # fallbacks the poller's messages were stored with EMPTY
            # sender/recipient/content (and meaningless embeddings) — the same
            # bug class that hit Telegram.
            sender = (
                message_data.get("from")
                or message_data.get("sender_email")
                or message_data.get("sender")
            )
            recipient = message_data.get("to") or message_data.get("recipient")
            content = (
                message_data.get("body")
                or message_data.get("content")
                or ""
            )
            _email_tables: List[Dict] = []
            raw_html: Optional[str] = None
            if str(message_data.get("content_type", "")).lower() == "html":
                # Style preservation (shared mechanism): the tag-stripped
                # text below is what search indexes, but signatures/table
                # styling/links live only in the original markup. Keep a
                # size-capped raw HTML copy in metadata so agents can
                # reproduce the exact formatting.
                _, raw_html = _extract_raw_markup(content, message_data,
                                                  message_data.get("content_type"))
                content, _email_tables = _html_to_text_with_tables(content)
            # Secrets redaction: email bodies are attacker-controlled text that
            # agents recall later. Reuse the document-path redactor so stored
            # content never carries live credentials. Best-effort — a redactor
            # failure must never block ingestion. Kill switch:
            # ATOM_EMAIL_REDACTION_ENABLED (default on).
            if os.getenv("ATOM_EMAIL_REDACTION_ENABLED", "true").lower() == "true":
                try:
                    from core.secrets_redactor import get_secrets_redactor

                    content = get_secrets_redactor().redact(content).redacted_text
                except Exception:
                    pass
            ts_raw = message_data.get("date") or message_data.get("timestamp")
            timestamp = (
                ts_raw
                if isinstance(ts_raw, datetime)
                else datetime.fromisoformat(
                    ts_raw or datetime.now().isoformat()
                )
            )
            direction = message_data.get("direction") or (
                "outbound" if message_data.get("from") == "user" else "inbound"
            )
            # Mailbox-owner attribution: knowledge extraction and
            # communication intelligence read metadata["user_id"] (top level,
            # not nested in email_metadata) to scope what they learn to the
            # owning account. Only set when the source provides it, so the
            # existing "default_user" fallback downstream stays intact.
            _inner_meta = message_data.get("metadata") or {}
            _email_meta = {
                "message_id": message_data.get("message_id"),
                "thread_id": message_data.get("thread_id"),
                "email_metadata": _inner_meta,
            }
            if _email_tables:
                # Structured table data (markdown + rows) — agents recognize
                # the table in ingested data and can rebuild it as a real
                # HTML table in the email canvas (editor-taught).
                _email_meta["tables"] = _email_tables[:5]
            if raw_html:
                _email_meta["html_body"] = raw_html
            if _inner_meta.get("user_id"):
                _email_meta["user_id"] = _inner_meta["user_id"]
            return {
                "id": message_data.get("id", f"email_{datetime.now().isoformat()}"),
                "app_type": app_type,
                "timestamp": timestamp,
                "direction": direction,
                "sender": sender,
                "recipient": recipient,
                "subject": message_data.get("subject"),
                "content": content,
                "attachments": message_data.get("attachments", []),
                "metadata": _email_meta,
                "status": "active",
                "priority": message_data.get("priority", "normal"),
                "tags": message_data.get("tags", [])
            }
        
        # Generic normalization for other apps
        else:
            # Styling preservation for EVERY communication app (Slack, Teams,
            # Telegram, Discord, Google Chat, SMS, …): recover platform link
            # syntax into markdown links and keep style-bearing raw markup
            # (HTML bodies, rich payloads) size-capped in metadata. Plain
            # text passes through untouched — never-raise.
            _raw_content = (
                message_data.get("content")
                or message_data.get("text")
                or message_data.get("body")
                or ""
            )
            _content_type = message_data.get("content_type")
            _meta_key, _raw_markup = _extract_raw_markup(
                _raw_content, message_data, _content_type)
            if _raw_markup and _meta_key == "html_body":
                # Rich variant present: derive the stored text from the
                # markup so links survive (Teams emits html_content alongside
                # a link-stripped plain text field).
                _generic_content = _shared_html_to_text(_raw_markup)
            else:
                _generic_content = _preserve_links_general(
                    _raw_content if isinstance(_raw_content, str) else str(_raw_content)
                )

            _generic_meta = message_data.get("metadata", {})
            if _raw_markup:
                if isinstance(_generic_meta, dict):
                    _generic_meta = {**_generic_meta, _meta_key: _raw_markup}
                else:
                    # Some producers hand metadata over JSON-encoded; unwrap,
                    # attach, re-encode — never raise, never lose the rest.
                    try:
                        import json as _json
                        _parsed = _json.loads(_generic_meta) if isinstance(_generic_meta, str) else {}
                        if isinstance(_parsed, dict):
                            _parsed[_meta_key] = _raw_markup
                            _generic_meta = _json.dumps(_parsed)
                    except Exception:
                        pass

            _generic_timestamp = message_data.get(
                "timestamp", datetime.now().isoformat()
            )
            return {
                "id": message_data.get("id", f"{app_type}_{datetime.now().isoformat()}"),
                "app_type": app_type,
                "timestamp": (
                    _generic_timestamp
                    if isinstance(_generic_timestamp, datetime)
                    else datetime.fromisoformat(_generic_timestamp)
                ),
                "direction": message_data.get("direction", "inbound"),
                "sender": message_data.get("sender"),
                "recipient": message_data.get("recipient"),
                "subject": message_data.get("subject"),
                # Field-name fallbacks across platforms: Telegram/Discord use
                # "text", email-ish sources use "body", others "content".
                # Without this, Telegram messages were stored with EMPTY
                # content (and meaningless embeddings).
                "content": _generic_content,
                "attachments": message_data.get("attachments", []),
                "metadata": _generic_meta,
                "status": message_data.get("status", "active"),
                "priority": message_data.get("priority", "normal"),
                "tags": message_data.get("tags", [])
            }
    
    def _generate_embedding(self, text: str) -> List[float]:
        """Generate embedding for text content"""
        return self.memory_manager.generate_embedding(text)
    
    def get_ingestion_stats(self) -> Dict[str, Any]:
        """Get ingestion statistics"""
        try:
            # Get metadata from LanceDB. The metadata table is created on
            # first ingest — before that it is None, and .search() on None
            # is what crashed this method on every call (live boot log).
            metadata_table = getattr(self.memory_manager, "metadata_table", None)
            if metadata_table is None:
                return {
                    "configured_apps": list(self.ingestion_configs.keys()),
                    "active_streams": list(self.active_streams.keys()),
                    "total_messages": 0,
                    "app_stats": {},
                }
            metadata = metadata_table.search().to_pandas()
            
            stats = {
                "configured_apps": list(self.ingestion_configs.keys()),
                "active_streams": list(self.active_streams.keys()),
                "total_messages": 0,
                "app_stats": {}
            }
            
            for _, row in metadata.iterrows():
                stats["app_stats"][row["app_type"]] = {
                    "total_messages": row["total_messages"],
                    "last_ingested": row["last_ingested"],
                    "status": row["status"]
                }
                stats["total_messages"] += row["total_messages"]
            
            return stats
            
        except Exception as e:
            logger.error(f"Error getting ingestion stats: {str(e)}")
            return {"error": str(e)}

# Handle multiple managers for physical isolation
_workspace_memory_managers: Dict[str, 'LanceDBMemoryManager'] = {}


def _filter_communication_records_by_owner(
    records: List[Dict], owner_user_id: Optional[str]
) -> List[Dict]:
    """Enforce the mailbox-ownership boundary on communication retrieval.

    Records are kept when they carry no owner stamp (legacy rows and webhook
    sources that don't stamp yet — filtering them out would make whole
    corpora vanish from recall) or when their stamp matches the requesting
    owner. Records stamped for a DIFFERENT owner are dropped: one account's
    private mail must not surface in another account's context. The stored
    ``metadata`` column is a JSON string, so the check parses per record.
    ``owner_user_id=None`` (background/internal callers) returns everything.
    """
    if not owner_user_id:
        return list(records or [])
    kept: List[Dict] = []
    for rec in records or []:
        meta = rec.get("metadata")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except Exception:
                meta = None
        owner = meta.get("user_id") if isinstance(meta, dict) else None
        if owner is None or owner == owner_user_id:
            kept.append(rec)
    return kept


def get_memory_manager(workspace_id: Optional[str] = None) -> LanceDBMemoryManager:
    """Get workspace-isolated memory manager"""
    ws_id = workspace_id or "default"
    if ws_id not in _workspace_memory_managers:
        _workspace_memory_managers[ws_id] = LanceDBMemoryManager(workspace_id=ws_id)
    return _workspace_memory_managers[ws_id]

# Legacy instance for backward compatibility
memory_manager = get_memory_manager()

def get_ingestion_pipeline(workspace_id: Optional[str] = None) -> CommunicationIngestionPipeline:
    """Get workspace-aware ingestion pipeline.

    One instance per workspace, process-wide. The pipeline carries poller
    state (fetch cursors, seen-id set, a running poller task) — a fresh
    instance per call meant two pollers could run against the same
    poll_fetch_state.json, each re-saving its own snapshot and reverting the
    other's cursor progress (Sep 2026: the seen-id-ghost heal kept being
    undone by the second instance's stale cursors).
    """
    ws_id = workspace_id or "default"
    existing = _pipeline_instances.get(ws_id)
    if existing is None:
        existing = CommunicationIngestionPipeline(get_memory_manager(ws_id))
        _pipeline_instances[ws_id] = existing
    return existing


_pipeline_instances: Dict[str, CommunicationIngestionPipeline] = {}

ingestion_pipeline = get_ingestion_pipeline()

# Export for use
__all__ = [
    'CommunicationAppType',
    'IngestionStatus',
    'CommunicationData',
    'IngestionConfig',
    'LanceDBMemoryManager',
    'CommunicationIngestionPipeline',
    'memory_manager',
    'ingestion_pipeline'
]
