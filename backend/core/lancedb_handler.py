from __future__ import annotations

"""
LanceDB Handler for ATOM Platform
Provides comprehensive vector database operations with LanceDB
"""

import asyncio
import contextlib
import json
import logging
import os
import re
import threading

try:
    import pyarrow as pa
except ImportError:
    pa = None

logger = logging.getLogger(__name__)
# Lazy load Numpy to prevent Windows hang
try:
    import importlib.util

    if importlib.util.find_spec("numpy") is not None:
        NUMPY_AVAILABLE = True
    else:
        NUMPY_AVAILABLE = False
except (ImportError, BaseException) as e:
    NUMPY_AVAILABLE = False
    logger.warning(f"Numpy check failed: {e}")

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

from core.doc_freshness_service import FRESHNESS_FILTER_ENABLED
from core.lance_write_lock import process_table_write_lock, store_identity

if TYPE_CHECKING:  # pragma: no cover - typing only
    from core.chat_context_manager import ChatContextManager

# Lazy load Pandas to prevent Windows hang
try:
    import importlib.util

    if importlib.util.find_spec("pandas") is not None:
        PANDAS_AVAILABLE = True
    else:
        PANDAS_AVAILABLE = False
except (ImportError, BaseException) as e:
    PANDAS_AVAILABLE = False
    logger.warning(f"Pandas check failed: {e}")

# Lazy load LanceDB (Crucial for Windows hang prevention)
try:
    import importlib.util

    if importlib.util.find_spec("lancedb") is not None:
        LANCEDB_AVAILABLE = True
        # Don't import here, let methods import it locally or use TYPE_CHECKING
    else:
        LANCEDB_AVAILABLE = False
except (ImportError, BaseException) as e:
    LANCEDB_AVAILABLE = False
    logger.warning(f"LanceDB check failed: {e}")

# Define placeholders for type hints

Table = Any
LanceDBConnection = Any

def _resolve_local_db_path(path: str) -> str:
    """Anchor a relative LanceDB path to the backend/ directory.

    Agent memory must not depend on the launch CWD — a root-vs-backend
    launch previously pointed at two different memory stores. Relative
    paths (./data/atom_memory) are written against backend/, the documented
    launch dir; absolute and object-store URIs pass through untouched.
    """
    if not path or os.path.isabs(path) or path.startswith(("s3://", "db://", "gs://")):
        return path
    return os.path.normpath(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), path)
    )


# Embedded fallback path — used when an S3 URI is supplied but
# LANCEDB_CLOUD_ENABLED=false (Personal Edition). Keeps the two storage modes
# isolated without touching the rest of the handler.
LOCAL_DB_PATH_FALLBACK = _resolve_local_db_path(os.getenv("LANCEDB_URI", "./data/atom_memory"))

# Import sentence transformers for embeddings (Lazy load to prevent Windows hang)
try:
    import importlib.util

    # Check if installed without importing
    if importlib.util.find_spec("sentence_transformers") is not None:
        SENTENCE_TRANSFORMERS_AVAILABLE = True
    else:
        SENTENCE_TRANSFORMERS_AVAILABLE = False
except (ImportError, BaseException) as e:
    SENTENCE_TRANSFORMERS_AVAILABLE = False
    logger.warning(f"Sentence transformers check failed: {e}")


# Import OpenAI for embeddings
# Import OpenAI for embeddings (Lazy load)
try:
    import importlib.util

    if importlib.util.find_spec("openai") is not None:
        OPENAI_AVAILABLE = True
    else:
        OPENAI_AVAILABLE = False
except (ImportError, Exception) as e:
    OPENAI_AVAILABLE = False
    logger.warning(f"OpenAI check failed: {e}")


# BYOK Integration
try:
    from core.byok_endpoints import get_byok_manager
except ImportError:
    get_byok_manager = None

# LLMService Integration
try:
    from core.llm_service import LLMService

except ImportError:
    LLMService = None


class MockEmbedder:
    """Deterministic mock embedder for testing when ML libs are missing"""

    def __init__(self, dim):
        self.dim = dim

    def encode(self, text, convert_to_numpy=False):
        # Generate pseudo-random vector based on text hash for consistency
        import hashlib

        hash_val = int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16)
        try:
            import numpy as np

            np.random.seed(hash_val % (2**32))
            vec = np.random.rand(self.dim).astype(np.float32)
            # Normalize vector to unit length
            norm = np.linalg.norm(vec)
            if norm > 0:
                vec = vec / norm
            return vec if convert_to_numpy else vec.tolist()
        except ImportError:
            # Fallback for no numpy
            import math
            import random

            random.seed(hash_val)
            vec = [random.random() for _ in range(self.dim)]
            norm = math.sqrt(sum(x * x for x in vec))
            if norm > 0:
                vec = [x / norm for x in vec]
            return vec


class DocumentListingUnavailable(RuntimeError):
    """A complete, globally ordered document page could not be produced."""


class DocumentSearchUnavailable(RuntimeError):
    """A document search that must be complete could not be read.

    Distinct from an empty result on purpose: an unreadable store may not be
    reported as "the corpus contains no match".
    """


class LanceDBHandler:
    """LanceDB vector database handler with dual vector storage support"""

    def __init__(
        self,
        db_path: str = None,
        workspace_id: Union[str, None] = None,
        tenant_id: Union[str, None] = None,
        db: Any = None,  # SQLAlchemy session for BYOK key lookup
        embedding_provider: str = "fastembed",
        embedding_model: str = "text-embedding-3-small",
    ):
        # Determine DB path (S3 or local)
        self.db_path = _resolve_local_db_path(db_path or os.getenv("LANCEDB_URI", "./data/atom_memory"))

        self.workspace_id = workspace_id or "default"
        self.tenant_id = tenant_id or "default"

        # Embedding configuration
        self.embedding_provider = os.getenv("EMBEDDING_PROVIDER", embedding_provider)
        self.embedding_model = os.getenv("EMBEDDING_MODEL", embedding_model)

        # Dual vector storage configuration: 'vector' (OpenAI default, 1536-dim)
        # and 'vector_fastembed' (FastEmbed, 384-dim — BAAI/bge-small-en-v1.5).
        # EmbeddingService writes/reads the fastembed column for coarse search;
        # dropping it here makes every add_embedding/similarity_search call with
        # vector_column="vector_fastembed" raise ValueError (dual-vector dead).
        self.vector_columns = {
            "vector": 1536,  # OpenAI (default) - text-embedding-3-small
            "vector_fastembed": 384,  # FastEmbed - BAAI/bge-small-en-v1.5
        }

        self.db = None
        self.embedder = None

        # Embeddings go through the dedicated EmbeddingService, which honors
        # EMBEDDING_PROVIDER (Personal Edition default: fastembed, local,
        # 384-dim) and only falls back to LLMService/OpenAI for cloud
        # providers. The previous direct-LLMService wiring ignored the
        # provider setting entirely — every embed attempted OpenAI and failed
        # on installs without an OpenAI key, breaking document ingestion,
        # hybrid search, and Knowledge VFS.
        try:
            from core.embedding_service import EmbeddingService

            # Same resolution as self.embedding_provider above so the vector
            # column dim and the embedder always agree.
            self.embedding_service = EmbeddingService(
                provider=self.embedding_provider
            )
        except Exception as emb_err:
            logger.warning(f"EmbeddingService unavailable: {emb_err}")
            self.embedding_service = None

        logger.info(
            f"LanceDBHandler initialized. ID: {id(self)}. LANCEDB_AVAILABLE: {LANCEDB_AVAILABLE}"
        )
        self.embedder = None

    def _ensure_db(self):
        """Ensure DB is initialized before use"""
        if self.db is None and LANCEDB_AVAILABLE:
            logger.info("Lazy loading LanceDB connection...")
            self._initialize_db()

    def _ensure_embedder(self):
        """Ensure embedder is initialized before use"""
        if self.embedder is None:
            logger.info("Lazy loading embedder on first use...")
            self._initialize_embedder()

    def _initialize_db(self):
        """Initialize LanceDB connection"""
        try:
            # Handle local path creation
            if not self.db_path.startswith("s3://"):
                self.db_path = os.path.abspath(self.db_path)
                # Dangling-symlink probe (2026-09-05): the memory store may
                # live on the portable drive via symlink — if the drive is
                # unplugged, os.makedirs below fails with a cryptic ENOENT.
                # Fail with recovery instructions instead; db stays None so
                # the next call retries automatically once the drive is back.
                _probe = self.db_path
                while _probe != os.path.dirname(_probe):
                    if os.path.islink(_probe) and not os.path.exists(_probe):
                        logger.error(
                            "LanceDB store %s is a DANGLING SYMLINK — external "
                            "drive not mounted. Memory features are disabled "
                            "until the drive is reconnected (then retry "
                            "automatically). Run scripts/drive_status.sh to "
                            "diagnose; data is NOT lost (it lives on the "
                            "drive).", _probe,
                        )
                        raise FileNotFoundError(
                            f"External memory store not mounted: {_probe}"
                        )
                    _probe = os.path.dirname(_probe)
                os.makedirs(self.db_path, exist_ok=True)

            # Connect to database with storage options (required for R2/S3 endpoints)
            # Gated by LANCEDB_CLOUD_ENABLED — Personal Edition (embedded file-based)
            # never evaluates the S3/R2 codepath. SaaS edition flips the flag to true.
            from core.lancedb_config import LANCEDB_CLOUD_ENABLED
            storage_options = {}
            if self.db_path.startswith("s3://") and LANCEDB_CLOUD_ENABLED:
                endpoint = (
                    os.getenv("S3_ENDPOINT")  # R2 endpoint - check FIRST
                    or os.getenv("R2_ENDPOINT")
                    or os.getenv("AWS_ENDPOINT_URL")
                    or os.getenv("AWS_S3_ENDPOINT")
                )

                # Auto-construct Cloudflare R2 endpoint if account ID is present
                if not endpoint:
                    r2_account_id = os.getenv("CLOUDFLARE_R2_ACCOUNT_ID")
                    if r2_account_id:
                        endpoint = f"https://{r2_account_id}.r2.cloudflarestorage.com"

                # MUST have endpoint for R2 - otherwise defaults to AWS S3
                if not endpoint:
                    logger.error(
                        "S3_URI detected but no R2 endpoint configured! Will default to AWS S3 and fail."
                    )
                else:
                    storage_options["endpoint"] = endpoint
                    logger.info(f"Using R2 endpoint: {endpoint}")

                # Use R2 credentials ONLY - no fallback to AWS keys for R2 buckets
                # R2 keys are different from AWS keys and won't work with AWS S3
                access_key = os.getenv("R2_ACCESS_KEY_ID")
                secret_key = os.getenv("R2_SECRET_ACCESS_KEY")

                if not access_key or not secret_key:
                    logger.error(
                        "R2 credentials (R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY) not found!"
                    )
                else:
                    storage_options["aws_access_key_id"] = access_key
                    storage_options["aws_secret_access_key"] = secret_key
                    logger.info(f"Using R2 credentials (key ends with: ...{access_key[-4:]})")

                # R2 doesn't use AWS regions - set to 'auto' or omit
                storage_options["region"] = "auto"

            # Lazy import LanceDB to avoid module-level hang
            import lancedb

            # If db_path looks like S3 but cloud is disabled, downgrade to local
            # embedded storage so Personal Edition never attempts a cloud connect.
            if self.db_path.startswith("s3://") and not LANCEDB_CLOUD_ENABLED:
                logger.warning(
                    "LANCEDB_CLOUD_ENABLED=false — downgrading S3 URI to embedded "
                    "local path %s", LOCAL_DB_PATH_FALLBACK
                )
                self.db_path = os.path.abspath(LOCAL_DB_PATH_FALLBACK)
                os.makedirs(self.db_path, exist_ok=True)

            # For S3-compatible storage (R2), empty dict causes issues
            opts = storage_options if storage_options else None
            logger.info(
                f"Connecting to LanceDB at {self.db_path} with storage_options={list(opts.keys()) if opts else None}"
            )

            self.db = lancedb.connect(self.db_path, storage_options=opts)
            logger.info(f"LanceDB connected successfully")
            self._repair_known_schema_drift()
        except Exception as e:
            logger.error(f"Failed to initialize LanceDB at {self.db_path}: {e}")
            self.db = None

    # ── Schema-drift self-heal ────────────────────────────────────────────
    # Older stored tables predate columns that newer writers stamp via
    # extra_columns and newer readers prefilter on — the prefilter then dies
    # with "No field named X" and the whole feature leg degrades (live
    # 2026-09-07: episodes tables without agent_id killed every agent-scoped
    # episode recall). Repair: add the missing column(s) as strings, retry.

    _MISSING_FIELD_RE = re.compile(r"No field named ['\"]?([A-Za-z_][A-Za-z0-9_]*)")

    #: Tables known to have drifted: column → SQL default expression. Newer
    #: writers stamp these via extra_columns; the expressions backfill old
    #: rows from their metadata where possible. add_columns values are
    #: SQL EXPRESSIONS in this lancedb version — a type name like "string"
    #: fails with "Column string does not exist" (which silently broke the
    #: segmentation service's own repair until 2026-09-07).
    _KNOWN_TABLE_COLUMNS = {
        "episodes": {
            "agent_id": "coalesce(metadata['agent_id'], '')",
            "outcome": "coalesce(metadata['outcome'], '')",
        },
        "exchange_examples": {"label": "''"},
    }

    def ensure_columns(self, table_name: str, columns: Dict[str, str]) -> bool:
        """Add missing top-level columns to a stored table (schema evolution).

        Values are SQL default expressions evaluated against existing rows.
        True when every requested column exists afterwards (added now, or
        already present); False when the table is absent or repair failed.
        """
        try:
            with self._write_guard(table_name):
                table = self.get_table(table_name)
                if table is None:
                    return False
                existing = {f.name for f in table.schema}
                missing = {c: t for c, t in columns.items() if c not in existing}
                if not missing:
                    return True
                table.add_columns(missing)
            logger.info(
                f"LanceDB schema repair: added {sorted(missing)} to '{table_name}'"
            )
            return True
        except Exception as e:  # noqa: BLE001 — repair is best-effort
            logger.warning(f"LanceDB schema repair failed for '{table_name}': {e}")
            return False

    def _repair_missing_column(self, table_name: str, err: Exception) -> bool:
        """True when `err` was a missing-column schema error AND the column
        was added now (caller should retry the query once)."""
        m = self._MISSING_FIELD_RE.search(str(err))
        if not m:
            return False
        col = m.group(1)
        try:
            table = self.get_table(table_name)
        except Exception:  # noqa: BLE001
            return False
        if table is None:
            return False
        if col in {f.name for f in table.schema}:
            return False  # column exists — the error was something else
        return self.ensure_columns(table_name, {col: "''"})

    def _repair_known_schema_drift(self) -> None:
        """Apply the known-drift map to every table that already exists.
        Cheap schema introspection, runs once per handler connect."""
        if self.db is None:
            return
        try:
            names = set(self.db.table_names())
        except Exception:  # noqa: BLE001
            return
        for table_name, columns in self._KNOWN_TABLE_COLUMNS.items():
            if table_name not in names:
                continue
            try:
                # Schema evolution is a table mutation: hold the same lock a
                # re-embed swap holds so the two cannot interleave.
                with self._write_guard(table_name):
                    table = self.get_table_nocheck(table_name)
                    if table is None:
                        continue
                    existing = {f.name for f in table.schema}
                    missing = {c: expr for c, expr in columns.items() if c not in existing}
                    if not missing:
                        continue
                    try:
                        table.add_columns(missing)
                    except Exception:  # noqa: BLE001 — expression unsupported: plain empty strings
                        table.add_columns({c: "''" for c in missing})
                logger.info(
                    f"LanceDB schema repair: added {sorted(missing)} to "
                    f"'{table_name}' in {self.db_path}"
                )
            except Exception as e:  # noqa: BLE001 — never block connect
                logger.debug(f"schema drift check skipped for {table_name}: {e}")

    def _initialize_embedder(self):
        """Deprecated. Logic moved to LLMService."""
        pass

    def _init_local_embedder(self):
        """Deprecated. Logic moved to LLMService."""
        pass

    def test_connection(self) -> dict[str, Any]:
        """Test LanceDB connection"""
        if not LANCEDB_AVAILABLE:
            return {"status": "error", "message": "LanceDB not available", "connected": False}

        self._ensure_db()
        try:
            if self.db is None:
                return {"status": "error", "message": "LanceDB not initialized", "connected": False}

            # List tables to test connection
            tables = self.db.table_names()
            return {
                "status": "success",
                "message": "LanceDB connection successful",
                "connected": True,
                "tables": tables,
                "db_path": self.db_path,
                "embedding_provider": self.embedding_provider,
            }

        except Exception as e:
            logger.error(f"LanceDB connection test failed: {e}")
            return {"status": "error", "message": "LanceDB connection test failed", "connected": False}

    def create_table(
        self,
        table_name: str,
        schema: Union[dict[str, Any], None] = None,
        vector_size: Union[int, None] = None,
        dual_vector: bool = False,
        overwrite: bool = False,
    ) -> Union[Table, None]:
        """
        Create a new table.

        Args:
            table_name: Name of the table
            schema: Optional custom schema
            vector_size: Vector size for 'vector' column (default: 1536)
            dual_vector: Accepted for API compatibility with add_embedding

        Returns:
            LanceDB Table object or None if failed
        """
        self._ensure_db()
        if self.db is None:
            logger.error("LanceDB not initialized")
            return None

        try:
            if schema is None:
                # Vector column must match the ACTIVE embedding provider's
                # true output dim. When the caller doesn't pin a size, infer
                # it from the provider (fastembed→384, else 1536); an explicit
                # vector_size (e.g. the re-embed migration passing the sample
                # embedding's length) is always honored.
                if vector_size is None:
                    if self.embedding_provider == "fastembed":
                        vector_size = 384
                    else:
                        vector_size = 1536

                # Knowledge-graph tables need the edge columns IN ADDITION to
                # the standard document columns (query_knowledge_graph reads
                # text/source; add_knowledge_edge writes from_id/to_id/type).
                # The old `elif table_name == "knowledge_graph"` branch was
                # unreachable dead code (schema is None always entered the
                # first branch), so KG tables were created with the document
                # schema and every edge insert failed on schema mismatch.
                is_knowledge_graph = table_name == "knowledge_graph"

                fields = [
                    pa.field("id", pa.string()),
                    pa.field("user_id", pa.string()),
                    pa.field("workspace_id", pa.string()),
                    pa.field("text", pa.string()),
                    pa.field("source", pa.string()),
                    pa.field("metadata", pa.string()),
                    pa.field("created_at", pa.string()),
                    pa.field("vector", pa.list_(pa.float32(), vector_size)),
                ]

                if is_knowledge_graph:
                    fields.extend(
                        [
                            pa.field("from_id", pa.string()),
                            pa.field("to_id", pa.string()),
                            pa.field("type", pa.string()),
                        ]
                    )

                # Freshness columns are top-level and filterable (the search
                # freshness filter reads them natively). New documents tables
                # get them from day one; existing tables are migrated in
                # add_document when an extra column is missing.
                if table_name == "documents":
                    fields.extend(
                        [
                            pa.field("freshness_status", pa.string()),
                            pa.field("source_modified_at", pa.string()),
                            pa.field("source_url", pa.string()),
                        ]
                    )

                if dual_vector:
                    fields.append(
                        pa.field("vector_fastembed", pa.list_(pa.float32(), 384))
                    )

                schema = pa.schema(fields)

            # Create table — CREATE-IF-MISSING, never overwrite. The old
            # mode="overwrite" silently DROPPED an existing table (and every
            # row in it) whenever this method ran against a table that
            # already existed, e.g. on handler re-init after an embedding
            # provider switch. Overwrite is now an explicit opt-in.
            # Create/open under the per-table write lock: a concurrent
            # re-embed swap also replaces this table with one commit, and an
            # unlocked create would either collide with it or append to a
            # dataset the swap then overwrites.
            with self._write_guard(table_name):
                try:
                    existing = self.db.open_table(table_name)
                except Exception:
                    existing = None

                if existing is not None and not overwrite:
                    logger.info(
                        f"Table '{table_name}' already exists — opening it "
                        f"(pass overwrite=True to explicitly reset it)"
                    )
                    try:
                        self._check_embedding_identity(table_name, existing)
                    except Exception:
                        pass
                    return existing

                if existing is not None and overwrite:
                    self.db.drop_table(table_name)
                    logger.warning(f"Table '{table_name}' explicitly reset (overwrite=True)")

                table = self.db.create_table(table_name, schema=schema)
                logger.info(f"Table '{table_name}' created successfully")
                try:
                    self._register_identity_from_schema(table_name, table.schema)
                except Exception:
                    pass
                return table

        except Exception as e:
            logger.error(f"Failed to create table '{table_name}': {e}")
            return None

    def get_table(self, table_name: str) -> Union[Table, None]:
        """Get existing table.

        Resolves by DIRECT open first — the previous names()-listing check
        missed tables whose manifest was mid-commit from a concurrent writer
        (in-process sync loop + read-path ingestion + app sync all write
        'documents'), sending every write down the create path where it
        collided with the existing table ("Unable to create dir
        _transactions: File exists", lance discussions #1888: concurrent
        writes are unsafe) and silently returned write_failed. open_table is
        authoritative; the listing is only a fallback for not-found probing.
        """
        self._ensure_db()
        if self.db is None:
            logger.error("LanceDB not initialized")
            return None

        try:
            table = self.db.open_table(table_name)
            # Registry check is a cheap dict compare; it schedules a
            # background re-embed when the active embedding model no
            # longer matches the one that produced the table's vectors.
            try:
                self._check_embedding_identity(table_name, table)
            except Exception:
                pass
            return table
        except Exception as open_err:
            # Not-found is the expected miss; anything else may be a
            # transient mid-commit state — the names listing decides.
            try:
                if table_name in self.db.table_names():
                    table = self.db.open_table(table_name)
                    try:
                        self._check_embedding_identity(table_name, table)
                    except Exception:
                        pass
                    return table
                return None
            except Exception as e:
                logger.error(f"Failed to get table '{table_name}': {e}")
                return None

    # ------------------------------------------------------------------
    # Embedding-model identity & background re-embedding migration
    # ------------------------------------------------------------------

    # Per-table write serialization (STRUCTURAL FIX 2026-09-07): every writer
    # in this process (hybrid sync loop, read-path ingestion, app-record
    # sync, episodes archival) reaches LanceDB through this handler, and
    # lance's local-FS commit path races when table.add() calls overlap —
    # "_transactions: File exists (os error 17)" — leaving ingestion silently
    # write_failed for hours (live: nothing newer than 2026-09-06 in memory).
    # lance discussions #1888: concurrent writes are unsafe; appends must be
    # serialized per table. Class-level so all handler instances share locks.
    #
    # The re-embed migration (2026-11-11) is the reason every mutation path
    # takes these: it replaces the WHOLE table with a single commit, so a
    # write/delete that lands between its snapshot and that commit would be
    # silently overwritten.  Holding the lock across the final reconcile+commit
    # (and re-resolving the live table INSIDE the lock, never a handle captured
    # before it) makes same-process overlap safe.
    #
    # CROSS-PROCESS (2026-11-11): an RLock says nothing to a second OS process.
    # A two-process probe reproduced the loss exactly: process B's
    # ``add_document`` committed and read back its own row, then the migration's
    # overwrite (built from A's snapshot) erased it.  ``_write_guard`` therefore
    # holds BOTH the in-process RLock and an OS advisory lock on a per-(store,
    # table) lock file (``core.lance_write_lock``) for every mutation and for
    # the migration's reconcile+swap.  See that module for the local-FS
    # topology limits.
    #
    # RLock because a writer that holds the lock may call create_table/
    # ensure_columns, which take the same per-table lock.
    _TABLE_WRITE_LOCKS: Dict[str, "threading.RLock"] = {}
    _TABLE_WRITE_LOCKS_GUARD = threading.Lock()
    # Nesting depth of the cross-process lock per (store, table).  Guarded by
    # the RLock itself: only the thread holding that RLock touches its entry.
    _TABLE_WRITE_DEPTH: Dict[tuple, int] = {}
    _TABLE_WRITE_HELD: Dict[tuple, bool] = {}

    # Commit-race error signatures worth one bounded retry.
    _TRANSIENT_COMMIT_RE = re.compile(r"(?i)file exists \(os error 17\)|_transactions|object writer|object store.*conflict")

    @classmethod
    def _write_lock(cls, table_name: str) -> "threading.RLock":
        with cls._TABLE_WRITE_LOCKS_GUARD:
            lock = cls._TABLE_WRITE_LOCKS.get(table_name)
            if lock is None:
                lock = threading.RLock()
                cls._TABLE_WRITE_LOCKS[table_name] = lock
            return lock

    @contextlib.contextmanager
    def _write_guard(self, table_name: str):
        """Hold the in-process AND cross-process mutation lock for a table.

        Yields ``True`` when the OS lock is held.  A local store that cannot
        take its lock raises ``WriteLockUnavailable`` before the mutation
        runs, so the caller's exception path reports failure and nothing is
        written.  Yields ``False`` only where there is no lock to take: a
        non-local store (ordinary writes stay best effort, as before) or a
        local store directory that does not exist yet.
        """
        key = (store_identity(self.db_path), table_name)
        depth = self._TABLE_WRITE_DEPTH
        held_flags = self._TABLE_WRITE_HELD
        with self._write_lock(table_name):
            if depth.get(key, 0) > 0:
                depth[key] += 1
                try:
                    yield held_flags.get(key, False)
                finally:
                    depth[key] -= 1
                return
            with process_table_write_lock(self.db_path, table_name) as held:
                depth[key] = 1
                held_flags[key] = held
                try:
                    yield held
                finally:
                    depth[key] = 0
                    held_flags[key] = False

    def write_lock(self, table_name: str) -> "threading.RLock":
        """Deprecated in-process-only handle on the per-table mutation lock.

        It does NOT exclude other OS processes.  Use :meth:`mutation_guard`
        (or a locked handler method such as ``delete_rows_by_filter``) for any
        code that resolves and mutates a handler-owned table directly.
        """
        return self._write_lock(table_name)

    def mutation_guard(self, table_name: str):
        """Public cross-process mutation guard for handler-owned tables.

        Any code that mutates a handler-owned table outside this class (e.g.
        a raw ``table.add``/``table.delete`` through ``get_table``) MUST wrap
        the resolve+mutate in ``with handler.mutation_guard(table_name):``.
        Otherwise a concurrent re-embed migration in this OR another process
        can replace the table underneath the mutation and drop it.
        """
        return self._write_guard(table_name)

    @classmethod
    def _add_with_retry(cls, table, records, *, attempts: int = 3, backoff_s: float = 0.25) -> bool:
        """table.add() under the per-table write guard, retrying transient
        commit races (mid-commit manifest states from a concurrent writer in
        another process, or crashed-writer residue). Returns True on success."""
        import time as _time

        last_err: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                table.add(records)
                return True
            except Exception as e:  # noqa: BLE001 — classified below
                last_err = e
                if not cls._TRANSIENT_COMMIT_RE.search(str(e)):
                    raise  # real schema/data error — caller handles
                _time.sleep(backoff_s * (attempt + 1))
        # Final attempt without classification: surface the raw error.
        table.add(records)
        return True

    # Migration jobs in flight across ALL handler instances (handlers are
    # created per-request in places; one shared set prevents duplicate work).
    _reembed_inflight: "set[str]" = set()
    _reembed_lock = threading.Lock()

    def _active_embedding_identity(self) -> Dict[str, Any]:
        """The embedder currently in effect (provider/model resolved like
        the vector-column sizing logic in create_table)."""
        provider = self.embedding_provider
        if self.embedding_service is not None:
            svc_provider = getattr(self.embedding_service, "provider", None)
            provider = str(getattr(svc_provider, "value", svc_provider) or provider)
            model = getattr(self.embedding_service, "model", None) or self.embedding_model
        else:
            model = self.embedding_model
        return {"provider": str(provider), "model": str(model)}

    def _register_identity_from_schema(self, table_name: str, schema: Any) -> None:
        """Adopt a table's current schema into the registry (first sighting)."""
        from core import embedding_registry

        if embedding_registry.get(table_name) is not None:
            return
        dim = embedding_registry.dim_from_schema(schema)
        if dim is None:
            return
        active = self._active_embedding_identity()
        embedding_registry.set_identity(
            table_name, active["provider"], active["model"], dim
        )

    def _check_embedding_identity(self, table_name: str, table: "Table") -> None:
        """Compare the table's recorded embedding identity against the
        active embedder; schedule a background re-embed on any mismatch."""
        from core import embedding_registry

        identity = embedding_registry.get(table_name)
        active = self._active_embedding_identity()

        if identity is None:
            self._register_identity_from_schema(table_name, table.schema)
            return

        schema_dim = embedding_registry.dim_from_schema(table.schema)
        state = embedding_registry.classify(
            identity, active["provider"], active["model"], schema_dim
        )
        if state == "match":
            return
        if state == "unregistered":
            self._register_identity_from_schema(table_name, table.schema)
            return

        logger.warning(
            f"Embedding model mismatch for '{table_name}': vectors were built "
            f"with {identity.get('provider')}/{identity.get('model')} "
            f"({identity.get('dim')}-dim) but the active embedder is "
            f"{active['provider']}/{active['model']} ({schema_dim}-dim) — "
            f"re-embedding in the background ({state})"
        )
        self._schedule_reembed(table_name)

    def _schedule_reembed(self, table_name: str) -> None:
        """Kick off a background re-embedding migration, at most one per table."""
        with self._reembed_lock:
            if table_name in LanceDBHandler._reembed_inflight:
                return
            LanceDBHandler._reembed_inflight.add(table_name)
        thread = threading.Thread(
            target=self._reembed_table_worker,
            args=(table_name,),
            daemon=True,
            name=f"reembed-{table_name}",
        )
        thread.start()

    #: Probe text used to learn the active embedder's true output dimension.
    _REEMBED_PROBE = "embedding model migration probe"

    def _read_rows_with_rowid(self, table: "Table") -> list[dict[str, Any]]:
        """Read every row plus Lance's ``_rowid`` for reconciliation.

        The migration snapshots outside the write lock so the live table keeps
        serving while embeddings are computed. ``_rowid`` is the identity that
        lets the final swap tell "row written while we were embedding" from
        "row deleted while we were embedding" — without it the overwrite would
        silently drop the write or resurrect the delete. Row ids are stable
        across appends; if a compaction ever renumbers them the worst case is
        re-embedding (rows classified as changed), never stale vectors.
        """
        return table.to_lance().to_table(with_row_id=True).to_pylist()

    def _reembed_row(self, row: dict[str, Any], target_dim: int) -> dict[str, Any]:
        """Return a copy of ``row`` whose ``vector`` is re-embedded.

        A failed embed retains the row. An unembedded document keeps its
        null vector, while existing embedded rows retain the zero fallback.
        """
        text = row.get("text") or row.get("content") or ""
        vec = self._coerce_embedding_vector(self.embed_text(text))
        if vec is None or len(vec) != target_dim:
            vec = None if row.get("vector") is None else [0.0] * target_dim
        migrated = dict(row)
        migrated["vector"] = vec
        if row.get("vector") is None and vec is not None:
            try:
                metadata = json.loads(row.get("metadata") or "{}")
            except (TypeError, ValueError):
                metadata = None
            if isinstance(metadata, dict):
                metadata.pop("embedding_status", None)
                migrated["metadata"] = json.dumps(metadata)
        return migrated

    @staticmethod
    def _migrated_schema(original_schema: Any, target_dim: int) -> Any:
        """The live schema with ONLY the ``vector`` column resized.

        The old worker recreated the table from the canonical document schema,
        which silently dropped every table-specific column (``outcome``,
        ``agent_id``, ``freshness_*``, knowledge-graph edge columns, …). The
        migrated rows then failed to append to the fresh table — AFTER the
        live table had been dropped. Preserving the observed schema keeps
        those columns (and their types, including null-only strings) intact.
        """
        fields = []
        found = False
        for field in original_schema:
            if field.name == "vector":
                fields.append(
                    pa.field(
                        "vector",
                        pa.list_(pa.float32(), target_dim),
                        nullable=field.nullable,
                        metadata=field.metadata,
                    )
                )
                found = True
            else:
                fields.append(field)
        if not found:
            raise ValueError("table has no 'vector' column to resize")
        return pa.schema(fields, metadata=original_schema.metadata)

    @staticmethod
    def _table_version(table: "Table") -> Optional[int]:
        """Dataset version of an open table handle (pinned at open time)."""
        try:
            version = getattr(table, "version", None)
            if version is not None:
                return int(version)
        except Exception:  # noqa: BLE001
            pass
        try:
            return int(table.to_lance().version)
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _same_row_identity(old: dict[str, Any], new: dict[str, Any]) -> bool:
        """True when two reads with the same ``_rowid`` describe the same row.

        ``_rowid`` identifies a physical row, but a whole-table replacement
        (another migration, a compaction) can make the same number refer to a
        different row in a later version. Reusing a snapshot vector across
        that boundary would paste one row's content onto another, so the
        migration re-embeds whenever the identity fields differ.
        """
        keys = ("id", "text", "created_at")
        return all(old.get(k) == new.get(k) for k in keys)

    def _reembed_table_worker(self, table_name: str) -> None:
        """Re-embed every row of ``table_name`` with the active embedder.

        Runs on a daemon thread so a model switch never blocks or fails
        requests: the old table keeps serving (stale) vectors until the
        migrated one replaces it.

        Safety contract (2026-11-11 — the old drop-then-rebuild lost data):

        1. Snapshot + embed WITHOUT the write lock, so normal writes continue.
        2. Under the per-table write lock (in-process RLock **and** the
           cross-process file lock, see ``core/lance_write_lock.py``), re-read
           the live table and build the result from the CURRENT rows, reusing
           snapshot vectors only where ``_rowid`` still identifies the same
           row. Rows added meanwhile are embedded and kept; rows deleted
           meanwhile are absent from the result (never resurrected).
        3. Replace the table with ONE ``mode="overwrite"`` commit built from
           the LIVE schema, fenced by the dataset version read under the
           lock: if a writer that ignored the lock committed in between, the
           swap is abandoned and re-reconciled instead of clobbering it.
           Readers see the old version until that commit lands (there is no
           window where the table is missing) and any failure before the
           commit leaves the original table untouched.  A local store whose
           lock cannot be acquired fails closed (no swap); a non-local store
           has no supported shared commit protocol, so the swap is refused.
        """
        from core import embedding_registry

        attempts = 3
        try:
            self._ensure_db()
            if self.db is None:
                return
            table = self.get_table_nocheck(table_name)
            if table is None:
                return

            # Re-check under the caller-visible identity: a previous worker
            # may have completed this migration between schedule and start.
            active = self._active_embedding_identity()
            state = embedding_registry.classify(
                embedding_registry.get(table_name),
                active["provider"],
                active["model"],
                embedding_registry.dim_from_schema(table.schema),
            )
            if state == "match":
                return

            # Learn the active embedder's true output dimension from a sample;
            # a dead embedder aborts the migration (original table untouched).
            # Normalize first: embed_text returns a NumPy array whenever numpy
            # is installed, and a bare truth-value test on one raises
            # "truth value of an array ... is ambiguous" (numpy >= 1.25),
            # aborting every re-embed before the table was touched.
            sample = self._coerce_embedding_vector(self.embed_text(self._REEMBED_PROBE))
            if sample is None or len(sample) == 0:
                logger.error(
                    f"Re-embed of '{table_name}' aborted: active embedder "
                    f"returned no vector"
                )
                return
            target_dim = len(sample)

            # ---- Phase 1: snapshot (live table keeps serving) --------------
            snapshot = self._read_rows_with_rowid(table)
            logger.info(
                f"Re-embedding '{table_name}': {len(snapshot)} rows -> {target_dim}-dim"
            )

            # ---- Phase 2: embed outside the write lock ---------------------
            migrated: dict[int, dict[str, Any]] = {}
            for row in snapshot:
                migrated[row["_rowid"]] = self._reembed_row(row, target_dim)
            snapshot = None

            # ---- Phase 3: reconcile overlapping mutations, then swap -------
            for attempt in range(1, attempts + 1):
                swapped = False
                with self._write_guard(table_name) as exclusive:
                    if not exclusive:
                        # Local stores fail closed inside _write_guard: an
                        # acquisition error raises before this body runs.  So
                        # False means the store is not a local filesystem we
                        # can fence (S3/GCS/Azure/db://), and there is no
                        # supported shared commit protocol for a whole-table
                        # overwrite.  REFUSE instead of trusting the version
                        # fence against commits from other replicas.
                        logger.error(
                            f"Re-embed of '{table_name}' aborted: "
                            f"'{self.db_path}' has no shared cross-process "
                            f"commit protocol (no local advisory lock); the "
                            f"whole-table overwrite is unsafe, live table "
                            f"left untouched"
                        )
                        return

                    live = self.get_table_nocheck(table_name)
                    if live is None:
                        # Dropped by an explicit delete while we were embedding —
                        # do not resurrect it from the snapshot.
                        logger.warning(
                            f"Re-embed of '{table_name}' aborted: table was "
                            f"dropped while migration was in progress"
                        )
                        embedding_registry.forget(table_name)
                        return

                    base_version = self._table_version(live)
                    current = self._read_rows_with_rowid(live)

                    # Build the result from the rows that exist RIGHT NOW.
                    # Deleted rows are simply absent (never resurrected); late
                    # writes are embedded here; snapshot vectors are reused
                    # only for the same identity, never across a rowid reuse.
                    data: list[dict[str, Any]] = []
                    reconciled = 0
                    for row in current:
                        previous = migrated.get(row["_rowid"])
                        if previous is not None and self._same_row_identity(previous, row):
                            migrated_row = dict(row)
                            migrated_row["vector"] = previous.get(
                                "vector", row.get("vector")
                            )
                        else:
                            migrated_row = self._reembed_row(row, target_dim)
                            reconciled += 1
                        migrated_row.pop("_rowid", None)
                        data.append(migrated_row)

                    schema = self._migrated_schema(live.schema, target_dim)

                    # Version fence: a writer that bypasses the lock (raw
                    # lancedb handle, another host on an object store) can
                    # commit between the read above and the overwrite below.
                    # Re-open and compare the pinned dataset versions; on a
                    # mismatch, reconcile again instead of overwriting.
                    latest = self.get_table_nocheck(table_name)
                    latest_version = (
                        self._table_version(latest) if latest is not None else None
                    )
                    if (
                        base_version is not None
                        and latest_version is not None
                        and latest_version != base_version
                    ):
                        logger.warning(
                            f"Re-embed of '{table_name}': concurrent commit "
                            f"v{base_version} -> v{latest_version} after the "
                            f"reconcile read; retrying "
                            f"({attempt}/{attempts})"
                        )
                        continue

                    # ONE atomic commit built from the live schema. A failure
                    # here (cast error, commit conflict, dead store)
                    # propagates below with the live table still on its old
                    # version.
                    try:
                        self.db.create_table(
                            table_name, data=data, schema=schema, mode="overwrite"
                        )
                    except Exception as commit_err:  # noqa: BLE001
                        if self._TRANSIENT_COMMIT_RE.search(str(commit_err)) and (
                            attempt < attempts
                        ):
                            logger.warning(
                                f"Re-embed of '{table_name}': transient commit "
                                f"race ({commit_err}); retrying "
                                f"({attempt}/{attempts})"
                            )
                            continue
                        raise

                    # Post-commit backstop for NON-participating writers: our
                    # overwrite should land exactly one version after the
                    # version it reconciled. More intervening versions means
                    # a commit we never saw was replaced. The parent version
                    # still exists in Lance history, so log the recovery
                    # pointer instead of pretending the swap was safe.
                    committed = self.get_table_nocheck(table_name)
                    committed_version = (
                        self._table_version(committed) if committed is not None else None
                    )
                    if (
                        base_version is not None
                        and committed_version is not None
                        and committed_version > base_version + 1
                    ):
                        logger.critical(
                            f"Re-embed of '{table_name}' overwrote "
                            f"{committed_version - base_version - 1} commit(s) it "
                            f"could not see (v{base_version} -> "
                            f"v{committed_version}); rows are recoverable from "
                            f"versions v{base_version + 1}..v{committed_version - 1} "
                            f"via checkout_version()"
                        )

                    embedding_registry.set_identity(
                        table_name, active["provider"], active["model"], target_dim
                    )
                    logger.info(
                        f"Re-embed of '{table_name}' complete: {len(data)} rows at "
                        f"{target_dim}-dim ({active['provider']}/{active['model']})"
                        + (
                            f" (+{reconciled} concurrent rows reconciled)"
                            if reconciled
                            else ""
                        )
                    )
                    swapped = True
                if swapped:
                    break
            else:
                logger.error(
                    f"Re-embed of '{table_name}' aborted after {attempts} "
                    f"attempts: concurrent commits kept landing between the "
                    f"reconcile read and the swap; live table left untouched"
                )
        except Exception as e:
            logger.error(f"Re-embed of '{table_name}' failed: {e}")
        finally:
            with self._reembed_lock:
                LanceDBHandler._reembed_inflight.discard(table_name)

    def get_table_nocheck(self, table_name: str) -> Union[Table, None]:
        """get_table without the identity check (used by the re-embed worker
        to avoid self-scheduling loops)."""
        self._ensure_db()
        if self.db is None:
            return None
        try:
            if table_name in self.db.table_names():
                return self.db.open_table(table_name)
        except Exception as e:
            logger.error(f"Failed to get table '{table_name}': {e}")
        return None

    def _resolve_table_for_write(
        self,
        table_name: str,
        *,
        vector_size: Union[int, None] = None,
        dual_vector: bool = False,
    ) -> Union[Table, None]:
        """Re-resolve (or create) the live table for a mutation.

        Callers MUST already hold ``self._write_guard(table_name)`` (or a
        locked handler method that wraps it). Resolving
        a table handle before taking the lock is unsafe: a re-embed swap
        replaces the dataset in one commit, and the stale handle would either
        fail with a commit conflict or write to a version the swap then
        overwrites. Re-opening inside the lock always targets the live table.

        Uses the public ``get_table`` (not ``get_table_nocheck``) so writers
        keep the identity check/registration behaviour they had before the
        lock was added — the migration's own swap uses the nocheck form.
        """
        table = self.get_table(table_name)
        if table is None:
            create_kwargs: Dict[str, Any] = {}
            if vector_size is not None:
                create_kwargs["vector_size"] = vector_size
            if dual_vector:
                create_kwargs["dual_vector"] = True
            table = self.create_table(table_name, **create_kwargs)
        return table

    @staticmethod
    def _has_column(table: "Table", column_name: str) -> bool:
        """True if a LanceDB table has ``column_name`` in its schema.

        Used by the freshness filter so it only applies to tables that
        actually carry the ``freshness_status`` column (older tables created
        before the feature lack it). Defensive: any error → False.
        """
        try:
            schema = table.schema
            names = {f.name for f in schema}
            return column_name in names
        except Exception:
            return False

    def drop_table(self, table_name: str) -> bool:
        """Drop a table"""
        self._ensure_db()
        if self.db is None:
            logger.error("LanceDB not initialized")
            return False

        try:
            with self._write_guard(table_name):
                if table_name in self.db.table_names():
                    self.db.drop_table(table_name)
                    logger.info(f"Table '{table_name}' dropped successfully")
            return True

        except Exception as e:
            logger.error(f"Failed to drop table '{table_name}': {e}")
            return False

    def _table_vector_size(self, table) -> Union[int, None]:
        """Fixed size of the table's 'vector' column, or None when the schema
        carries no fixed-size vector (or the table can't be introspected)."""
        try:
            for f in table.schema:
                if f.name == "vector" and hasattr(f.type, "list_size"):
                    return f.type.list_size
        except Exception:
            pass
        return None

    def embed_text(self, text: str) -> Union[Any, None]:
        """
        Embed text using unified LLMService.
        Sync version for legacy compatibility.

        Thread-safe: Can be called from any context (sync, async, thread executor).
        """
        if not self.embedding_service:
            logger.error("EmbeddingService not initialized")
            return None

        import asyncio

        # get_running_loop() only succeeds in the loop's OWN thread, so a
        # result means "called from the event-loop thread" — no separate
        # thread-id comparison exists or is needed. (The old
        # `loop._thread_id` probe crashed with AttributeError on uvloop,
        # which uvicorn runs, turning the async-context guard into an
        # embed failure on every production request.) On the loop thread
        # this shim must not block the loop: async callers go through
        # async_embed_text, or run this method via asyncio.to_thread.
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            try:
                return asyncio.run(self.async_embed_text(text))
            except Exception as e:
                logger.error(f"Failed to embed text (sync): {e}")
                return None
        logger.warning(
            "embed_text (sync) called from the event-loop thread; returning "
            "None. Use async_embed_text or wrap in asyncio.to_thread."
        )
        return None

    async def async_embed_text(self, text: str) -> Union[Any, None]:
        """
        Embed text using unified LLMService.
        Recommended async version.
        """
        if not self.embedding_service:
            logger.error("EmbeddingService not initialized")
            return None

        try:
            embedding = await self.embedding_service.generate_embedding(text)
            if NUMPY_AVAILABLE:
                import numpy as np

                return np.array(embedding)
            return embedding
        except Exception as e:
            logger.error(f"Failed to generate embedding: {e}")
            return None

    @staticmethod
    def _coerce_embedding_vector(value: Any) -> Union[list[float], None]:
        """Normalize an embedder output to a plain ``list[float]``.

        ``embed_text``/``async_embed_text`` return a NumPy array whenever numpy
        is installed — the normal production path — and NumPy arrays must not
        be used in truth-value tests (ambiguous "truth value of an array",
        numpy >= 1.25) or be handed to LanceDB raw. ``None`` passes through;
        empty output becomes ``[]`` so callers can keep treating it as
        "no vector". Non-numeric/malformed output also becomes ``None``
        (callers degrade to their zero-vector fallback rather than crashing).
        """
        if value is None:
            return None
        try:
            if hasattr(value, "tolist"):
                value = value.tolist()
            return [float(v) for v in value]
        except (TypeError, ValueError):
            return None

    def add_knowledge_edge(
        self,
        from_id: str,
        to_id: str,
        rel_type: str,
        description: str = "",
        metadata: dict[str, Any] = None,
        user_id: str = "default_user",
    ) -> bool:
        """Add a relationship edge to the knowledge graph"""
        if self.db is None:
            return False

        try:
            table_name = "knowledge_graph"

            # Generate embedding of the relationship description BEFORE the
            # write lock: model latency must not stall other writers. The
            # vector is resized to the live table's dimension under the lock
            # (a re-embed swap may change that dimension meanwhile).
            embedding = self.embed_text(description)
            vec = self._coerce_embedding_vector(embedding)

            # Create unique edge ID
            edge_id = f"{from_id}_{rel_type}_{to_id}"

            if metadata is None:
                metadata = {}

            # Create record (includes the standard columns so the record is
            # schema-complete for the knowledge_graph table)
            record = {
                "id": edge_id,
                "user_id": user_id,
                "workspace_id": self.workspace_id,
                "text": description,
                "source": "knowledge_graph",
                "from_id": from_id,
                "to_id": to_id,
                "type": rel_type,
                "metadata": json.dumps(metadata),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }

            # Resolve + append under the per-table write lock so a concurrent
            # re-embed swap cannot replace the table with our edge missing.
            with self._write_guard(table_name):
                table = self._resolve_table_for_write(table_name)
                if table is None:
                    return False
                vector_size = self._table_vector_size(table)
                if vector_size is None:
                    vector_size = self.vector_columns.get("vector_fastembed", 384) \
                        if "fastembed" in str(self.embedding_provider).lower() else 1536
                if vec is None:
                    # Embedding failed (dead embedder / event-loop sync call).
                    # The zero-vector fallback MUST match the table's fixed-size
                    # vector column — a hardcoded 1536 against a 384-dim table
                    # failed the FixedSizeList cast and silently dropped the edge.
                    logger.warning(
                        f"add_knowledge_edge: embed failed, writing {vector_size}-dim "
                        "zero vector (edge unsearchable until re-embedded)"
                    )
                    vec = [0.0] * vector_size
                elif len(vec) != vector_size:
                    # A SUCCESSFUL embed with the wrong dimension fails the same
                    # cast at table.add() (LanceError Arrow: "ListType can only
                    # be casted to FixedSizeListType…" — live 2026-09-03, edges
                    # dropped on every write while the embedder/table dims
                    # disagreed). Align to the table; the edge stays writable.
                    logger.warning(
                        f"add_knowledge_edge: embed dim {len(vec)} != table "
                        f"dim {vector_size} — resizing (edge unsearchable until "
                        "re-embedded at the table's dim)"
                    )
                    vec = (list(vec) + [0.0] * vector_size)[:vector_size]
                record["vector"] = vec
                self._add_with_retry(table, [record])
            logger.info(f"Knowledge edge added: {edge_id}")
            return True

        except Exception as e:
            logger.error(f"Failed to add knowledge edge: {e}")
            return False

    def add_document(
        self,
        table_name: str,
        text: str,
        source: str = "",
        metadata: dict[str, Any] = None,
        user_id: str = "default_user",
        workspace_id: Union[str, None] = None,
        doc_id: Union[str, None] = None,
        skip_ai_triggers: bool = False,
        extra_columns: Union[dict[str, Any], None] = None,
        allow_unembedded: bool = False,
        replace_existing: bool = False,
        expected_revision: Union[str, None] = None,
        write_revision: Union[str, None] = None,
        fact_actor: Union[str, None] = None,
        fact_action: Union[str, None] = None,
    ) -> bool:
        """
        Add a single document to memory

        Args:
            table_name: Name of the table to add document to
            text: Document text content
            source: Source of the document
            metadata: Optional metadata dictionary (serialized to JSON — NOT
                natively filterable; use ``extra_columns`` for fields you need
                to prefilter on, like ``outcome`` or ``agent_id``).
            user_id: User ID who owns the document
            workspace_id: Workspace ID
            doc_id: Optional document ID (will generate if not provided)
            skip_ai_triggers: If True, skip AI trigger coordinator and workflow triggers
                             (Use for system-generated updates to prevent loops)
            allow_unembedded: Permit documents to retain text with a null vector.
            replace_existing: Update exactly one existing workspace business fact.
            extra_columns: Optional dict of top-level columns merged into the
                record. These ARE natively filterable via ``filter_str`` (e.g.
                ``outcome``, ``agent_id``) — the discriminator fields that
                LanceDB prefilters on before vector search. Required for the
                outcome-prefilter pattern (cosine cannot separate pass/fail).
        """
        if self.db is None:
            self._ensure_db()
        if self.db is None:
            return False

        try:
            table = self.get_table(table_name)
            # If table is None, we will create it later with data to infer schema

            # SECURITY: Redact secrets before storage
            # This ensures API keys, passwords, and PII are NEVER stored in Atom Memory
            try:
                from core.secrets_redactor import get_secrets_redactor

                redactor = get_secrets_redactor()
                redaction_result = redactor.redact(text)

                if redaction_result.has_secrets:
                    logger.warning(
                        f"Redacted {len(redaction_result.redactions)} secrets/PII before storage"
                    )
                    text = redaction_result.redacted_text

                    # Add redaction metadata for audit
                    if metadata is None:
                        metadata = {}
                    metadata["_redacted_types"] = [r["type"] for r in redaction_result.redactions]
                    metadata["_redaction_count"] = len(redaction_result.redactions)
            except ImportError:
                logger.warning("Secrets redactor not available, storing text as-is")
            except Exception as redact_err:
                logger.error(f"Secrets redaction failed: {redact_err}, proceeding with caution")

            # Guard: don't embed empty/whitespace text. After redaction (or for
            # empty input), text may be "" — embedding it wastes an API call and
            # produces a junk near-zero vector that pollutes vector search (BUG-043).
            if not text or not text.strip():
                logger.warning("Skipping embedding for empty/redacted-to-empty text")
                return False

            # Generate embedding
            embedding = self.embed_text(text)
            if embedding is None:
                if not allow_unembedded or table_name != "documents":
                    return False
                metadata = {**(metadata or {}), "embedding_status": "unavailable"}
            vector = None
            if embedding is not None:
                vector = embedding.tolist() if hasattr(embedding, "tolist") else list(embedding)

            # Use provided doc_id or generate new one
            if doc_id is None:
                doc_id = str(datetime.now(timezone.utc).timestamp())

            # Record with user_id and workspace_id
            # Record with user_id and workspace_id

            # Serialize metadata to ensure schema flexibility (String instead of inferred Struct)
            import json

            serialized_metadata = json.dumps(metadata if metadata else {})

            record = {
                "id": doc_id,
                "user_id": user_id,
                "workspace_id": workspace_id or self.workspace_id,
                "text": text,
                "source": source,
                "metadata": serialized_metadata,
                "created_at": (
                    write_revision
                    if table_name == "business_facts" and write_revision is not None
                    else datetime.now(timezone.utc).isoformat()
                ),
                "vector": vector,
            }
            # Top-level filterable columns (outcome, agent_id, …). These must
            # be real columns — NOT inside the serialized metadata JSON — so
            # LanceDB can prefilter on them natively before vector search.
            if extra_columns:
                for k, v in extra_columns.items():
                    record[k] = v

            # Add to table
            try:
                # Resolve/create INSIDE the per-table write lock: a re-embed
                # swap replaces the table with one commit, and a handle taken
                # before the lock would be stale by the time we append.
                with self._write_guard(table_name):
                    table = self._resolve_table_for_write(table_name)
                    if table is None:
                        return False
                    # Tables created before a top-level column existed (e.g
                    # freshness_* on pre-feature documents tables) reject the
                    # write with "Field ... not found in target schema" —
                    # migrate them instead of losing the row.
                    if extra_columns:
                        missing = [
                            k
                            for k in extra_columns
                            if not self._has_column(table, k)
                        ]
                        if missing:
                            try:
                                table.add_columns({k: "''" for k in missing})
                                logger.info(
                                    f"Added missing column(s) {missing} to '{table_name}'"
                                )
                            except Exception as col_err:
                                logger.warning(
                                    f"Could not migrate columns {missing} on "
                                    f"'{table_name}': {col_err}"
                                )
                    # Durable fact revision history lives in its own top-level
                    # string column so it is filterable and never embedded in
                    # the serialized metadata JSON.
                    if table_name == "business_facts" and fact_action:
                        # Integration inserts can race with competing creators
                        # between an earlier existence check and this append.
                        # Re-check under the write guard so an existing fact is
                        # never inserted twice, and fail closed on read errors.
                        if not replace_existing and user_id == "integration_sync":
                            escaped_id = record["id"].replace("'", "''")
                            escaped_workspace_id = record["workspace_id"].replace(
                                "'", "''"
                            )
                            try:
                                existing_count = table.count_rows(
                                    f"id = '{escaped_id}' AND "
                                    f"workspace_id = '{escaped_workspace_id}'"
                                )
                            except Exception as count_err:
                                logger.error(
                                    f"Could not verify integration fact "
                                    f"uniqueness for '{record['id']}': {count_err}"
                                )
                                return False
                            if existing_count != 0:
                                return False

                        if not self._has_column(table, "fact_history"):
                            try:
                                table.add_columns({"fact_history": "CAST(NULL AS string)"})
                            except Exception as col_err:
                                logger.error(
                                    f"Could not add fact_history to "
                                    f"'{table_name}': {col_err}"
                                )
                                return False

                        history: list[dict[str, Any]] = []
                        prior_history_json = None
                        if replace_existing:
                            escaped_id = record["id"].replace("'", "''")
                            escaped_workspace_id = record["workspace_id"].replace(
                                "'", "''"
                            )
                            previous_rows = (
                                table.to_lance()
                                .to_table(
                                    columns=[
                                        "metadata",
                                        "created_at",
                                        "fact_history",
                                    ],
                                    filter=(
                                        f"id = '{escaped_id}' AND "
                                        f"workspace_id = '{escaped_workspace_id}'"
                                    ),
                                    limit=2,
                                )
                                .to_pylist()
                            )
                            if len(previous_rows) != 1:
                                return False
                            previous = previous_rows[0]
                            prior_history_json = previous.get("fact_history")
                            if prior_history_json:
                                try:
                                    loaded_history = json.loads(prior_history_json)
                                except (TypeError, ValueError) as history_err:
                                    logger.error(
                                        f"Unreadable fact history for "
                                        f"'{record['id']}': {history_err}"
                                    )
                                    return False
                                if not isinstance(loaded_history, list) or any(
                                    not isinstance(item, dict)
                                    for item in loaded_history
                                ):
                                    logger.error(
                                        f"Unreadable fact history for "
                                        f"'{record['id']}': expected a list of "
                                        "objects"
                                    )
                                    return False
                                history = loaded_history
                            if not history:
                                baseline = self._legacy_fact_history_snapshot(
                                    previous
                                )
                                if baseline is None:
                                    logger.error(
                                        f"Unreadable fact metadata for "
                                        f"'{record['id']}'"
                                    )
                                    return False
                                history = [baseline]

                        def fact_value(key: str) -> Any:
                            if metadata and key in metadata:
                                return metadata[key]
                            if extra_columns and key in extra_columns:
                                return extra_columns[key]
                            return record.get(key)

                        snapshot = {
                            "action": fact_action,
                            "actor": fact_actor or "unknown",
                            "revision": record["created_at"],
                            "fact": fact_value("fact") or text,
                            "citations": fact_value("citations"),
                            "reason": fact_value("reason"),
                            "domain": fact_value("domain"),
                            "verification_status": fact_value(
                                "verification_status"
                            ),
                        }
                        content_keys = (
                            "fact",
                            "citations",
                            "reason",
                            "domain",
                            "verification_status",
                        )
                        action_lower = str(fact_action).lower()
                        is_background_verified = (
                            fact_actor == "system"
                            and "verif" in action_lower
                        )
                        unchanged_background = (
                            is_background_verified
                            and bool(history)
                            and all(
                                history[-1].get(key) == snapshot[key]
                                for key in content_keys
                            )
                        )
                        if unchanged_background:
                            record["fact_history"] = (
                                prior_history_json
                                if prior_history_json
                                else json.dumps(history)
                            )
                        else:
                            history.append(snapshot)
                            record["fact_history"] = json.dumps(history)
                    records = [record]
                    if vector is None:
                        # Preserve the fixed-size vector type even in a batch
                        # where the only vector is null.
                        records = pa.Table.from_pylist(records, schema=table.schema)
                    if replace_existing:
                        if table_name != "business_facts":
                            return False
                        escaped_id = record["id"].replace("'", "''")
                        escaped_workspace_id = record["workspace_id"].replace("'", "''")
                        existing_count = table.count_rows(
                            f"id = '{escaped_id}' AND workspace_id = '{escaped_workspace_id}'"
                        )
                        if existing_count != 1:
                            return False
                        merge = table.merge_insert(["workspace_id", "id"])
                        if expected_revision is not None:
                            escaped_expected_revision = expected_revision.replace("'", "''")
                            merge = merge.when_matched_update_all(
                                where=(
                                    "target.created_at = "
                                    f"'{escaped_expected_revision}'"
                                )
                            )
                        else:
                            merge = merge.when_matched_update_all()
                        result = merge.execute(records)
                        return result.num_updated_rows == 1
                    else:
                        self._add_with_retry(table, records)
                logger.info(f"Document added to '{table_name}': {doc_id}")
                return True
            except Exception as e:
                logger.error(f"Failed to add document to LanceDB: {e}")
                return False

        except Exception as e:
            logger.error(f"Failed to add document to '{table_name}': {e}")
            return False

    def _legacy_fact_history_snapshot(
        self, row: dict[str, Any]
    ) -> Union[dict[str, Any], None]:
        """Build the baseline history entry for a row written before history existed."""
        import json

        metadata = row.get("metadata")
        if metadata:
            try:
                parsed_metadata = json.loads(metadata)
            except (TypeError, ValueError):
                return None
            if not isinstance(parsed_metadata, dict):
                return None
        else:
            parsed_metadata = {}
        return {
            "action": "baseline",
            "actor": "unknown",
            "revision": row.get("created_at"),
            "fact": parsed_metadata.get("fact"),
            "citations": parsed_metadata.get("citations"),
            "reason": parsed_metadata.get("reason"),
            "domain": parsed_metadata.get("domain"),
            "verification_status": parsed_metadata.get("verification_status"),
        }

    def list_fact_history(
        self, fact_id: str
    ) -> Union[list[dict[str, Any]], None]:
        """Return a fact's revision history in chronological order.

        Returns ``None`` when the fact is missing, ambiguous, or its stored
        history cannot be validated (fail closed).
        """
        import json

        try:
            if self.db is None:
                self._ensure_db()
            if self.db is None:
                return None
            table = self.get_table("business_facts")
            if table is None:
                return None

            escaped_id = str(fact_id).replace("'", "''")
            escaped_workspace_id = str(self.workspace_id).replace("'", "''")
            columns = ["metadata", "created_at"]
            if self._has_column(table, "fact_history"):
                columns.append("fact_history")
            rows = (
                table.to_lance()
                .to_table(
                    columns=columns,
                    filter=(
                        f"id = '{escaped_id}' AND "
                        f"workspace_id = '{escaped_workspace_id}'"
                    ),
                    limit=2,
                )
                .to_pylist()
            )
            if len(rows) != 1:
                return None

            row = rows[0]
            raw_history = row.get("fact_history")
            if not raw_history:
                baseline = self._legacy_fact_history_snapshot(row)
                return [baseline] if baseline is not None else None

            try:
                history = json.loads(raw_history)
            except (TypeError, ValueError):
                return None
            if not isinstance(history, list):
                return None

            required_keys = {
                "action",
                "actor",
                "revision",
                "fact",
                "citations",
                "reason",
                "domain",
                "verification_status",
            }
            for entry in history:
                if not isinstance(entry, dict):
                    return None
                if set(entry.keys()) != required_keys:
                    return None
                if not isinstance(entry["revision"], str):
                    return None
            try:
                return sorted(history, key=lambda entry: entry["revision"])
            except (KeyError, TypeError):
                return None
        except Exception as e:
            logger.error(f"Failed to read fact history for '{fact_id}': {e}")
            raise

    def index_stored_text_document(
        self, doc_id: str, workspace_id: str, content_hash: str,
    ) -> bool:
        """Add a vector to the exact existing text row without replacing it."""
        prior = self.get_document_by_id("documents", doc_id)
        if not prior or prior.get("workspace_id") != workspace_id:
            return False
        metadata = prior.get("metadata") or {}
        if (metadata.get("source_content_hash") != content_hash
                or metadata.get("embedding_status") != "unavailable"):
            return False
        vector = self._coerce_embedding_vector(self.embed_text(prior["text"]))
        if vector is None:
            return False

        import pyarrow.compute as pc

        with self._write_guard("documents"):
            table = self._resolve_table_for_write("documents")
            if table is None:
                return False
            matches = table.to_lance().to_table(
                columns=["id", "workspace_id", "text", "metadata", "vector", "freshness_status"],
                filter=pc.field("id") == doc_id, limit=2,
            ).to_pylist()
            if len(matches) != 1:
                return False
            current = matches[0]
            if (current["workspace_id"] != workspace_id
                    or current["freshness_status"] != "fresh"
                    or current["text"] != prior["text"]
                    or current["vector"] is not None
                    or json.loads(current["metadata"]) != metadata):
                return False
            if len(vector) != table.schema.field("vector").type.list_size:
                return False
            indexed_metadata = dict(metadata)
            indexed_metadata.pop("embedding_status")
            # The write guard serializes ordinary LanceDB writers. Bind the
            # update to the exact remaining null row as a second check.
            conditions = []
            for field in ("id", "workspace_id", "metadata", "freshness_status"):
                escaped = current[field].replace("'", "''")
                conditions.append(f"{field} = '{escaped}'")
            result = table.update(
                where=" AND ".join([*conditions, "vector IS NULL"]),
                values={"vector": vector, "metadata": json.dumps(indexed_metadata)},
            )
            return result.rows_updated == 1

    def _add_document_with_embedding(
        self,
        table_name: str,
        text: str,
        embedding: "list[float]",
        source: str = "",
        metadata: dict = None,
        user_id: str = "default_user",
        workspace_id: str = None,
    ) -> bool:
        """Add a document with a pre-computed embedding. Thread-safe.

        Separates embedding generation (async, needs DB session) from
        LanceDB write (sync, can run in thread executor).
        """
        if self.db is None:
            self._ensure_db()
        if self.db is None:
            return False

        try:
            import json
            from datetime import datetime, timezone

            doc_id = str(datetime.now(timezone.utc).timestamp())
            serialized_metadata = json.dumps(metadata if metadata else {})

            record = {
                "id": doc_id,
                "user_id": user_id,
                "workspace_id": workspace_id or self.workspace_id,
                "text": text,
                "source": source,
                "metadata": serialized_metadata,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "vector": list(embedding),
            }

            with self._write_guard(table_name):
                table = self._resolve_table_for_write(table_name)
                if table is None:
                    return False
                self._add_with_retry(table, [record])
            logger.info(f"Document added to '{table_name}': {doc_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to add document to '{table_name}': {e}")
            return False

    def add_documents_batch(self, table_name: str, documents: list[dict[str, Any]]) -> int:
        """Add multiple documents in batch"""
        if self.db is None:
            self._ensure_db()
        if self.db is None:
            return 0

        try:
            # Prepare batch records first to allow schema inference
            records = []
            for doc in documents:
                text = doc.get("text", "")
                source = doc.get("source", "")
                metadata = doc.get("metadata", {})
                doc_id = doc.get("id", str(datetime.now(timezone.utc).timestamp()))
                user_id = doc.get("user_id", "default_user")

                # Generate embedding
                embedding = self.embed_text(text)
                if embedding is None:
                    continue

                # Prepare record — same field contract as add_document
                # (metadata serialized; extra_columns merged TOP-LEVEL so
                # appends against the freshness_* schema don't fail).
                record = {
                    "id": doc_id,
                    "user_id": user_id,
                    "workspace_id": self.workspace_id,
                    "text": text,
                    "source": source,
                    "metadata": metadata if isinstance(metadata, str) else json.dumps(metadata),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "vector": embedding.tolist() if hasattr(embedding, "tolist") else list(embedding),
                }
                extra = doc.get("extra_columns")
                if isinstance(extra, dict):
                    record.update(extra)
                records.append(record)

            if not records:
                return 0

            # Resolve/create and append under ONE per-table lock — the re-embed
            # swap commits a whole new table, so a batch must not resolve its
            # handle before the lock and append to the replaced dataset.
            with self._write_guard(table_name):
                table = self._resolve_table_for_write(table_name)
                if table is not None:
                    self._add_with_retry(table, records)
                    logger.info(
                        f"Created table '{table_name}' and added "
                        f"{len(records)} documents"
                    )
                    return len(records)
                # Explicit-schema creation was unavailable: fall back to
                # data inference for custom/extra columns.
                table = self.db.create_table(table_name, data=records)
                logger.info(f"Created table '{table_name}' with inferred schema")
                return len(records)

        except Exception as e:
            logger.error(f"Failed to add batch documents to '{table_name}': {e}")
            return 0

    def search(
        self,
        table_name: str,
        query: str,
        user_id: str = None,
        limit: int = 10,
        filter_str: str = None,
        include_stale: bool = False,
        raise_on_error: bool = False,
        _query_embeddings: dict = None,
    ) -> list[dict[str, Any]]:
        """Search for documents in memory with optional user filtering.

        Freshness filter: when ``table_name == 'documents'`` and the freshness
        feature is enabled (``ATOM_FRESHNESS_FILTER_ENABLED``, default true),
        rows with a non-fresh ``freshness_status`` (stale/outdated/removed/
        superseded) are excluded from results by default. Pass
        ``include_stale=True`` to surface them (admin/observability). See
        core/doc_freshness_service.py.

        ``raise_on_error=True`` is for guarded reads (the legacy-namespace
        compatibility lane) that must not conflate an unreadable store with an
        empty one: a missing connection/embedding/scan raises
        :class:`DocumentSearchUnavailable`. A missing table stays an honest
        empty result. Default ``False`` preserves the historical degrade-to-[]
        contract for every existing caller.
        """
        self._ensure_db()
        if self.db is None:
            if raise_on_error:
                raise DocumentSearchUnavailable(
                    "LanceDB connection is unavailable")
            return []

        try:
            table = self.get_table(table_name)
            if table is None:
                return []

            # Reuse the caller's per-call scratch embedding when supplied.
            # Compare against None explicitly — embeddings may be numpy arrays,
            # whose truth value is ambiguous.
            query_vector = None
            if _query_embeddings is not None:
                query_vector = _query_embeddings.get(query)
            if query_vector is None:
                query_vector = self.embed_text(query)
                if _query_embeddings is not None:
                    _query_embeddings[query] = query_vector
            if query_vector is None:
                if raise_on_error:
                    raise DocumentSearchUnavailable(
                        "query embedding could not be produced")
                return []

            # Build search query (embed_text may return a list or numpy array)
            qv = query_vector.tolist() if hasattr(query_vector, "tolist") else list(query_vector)
            search_query = table.search(qv).limit(limit)

            # Apply workspace_id and user_id filter.
            # SECURITY: escape single quotes to prevent filter injection.
            filters = []

            # 1. Enforce Workspace Isolation
            if self.workspace_id:
                # LanceDB/DataFusion SQL string literals escape single quotes
                # by doubling them (''), NOT backslash-escaping (\''). The
                # latter either breaks the filter (parse error → empty results)
                # or can terminate the literal early. Matches _escape_like.
                safe_ws = str(self.workspace_id).replace("'", "''")
                filters.append(f"workspace_id == '{safe_ws}'")

            # 2. Apply User Filter
            if user_id:
                safe_user = str(user_id).replace("'", "''")
                filters.append(f"user_id == '{safe_user}'")

            # 3. Apply Custom Filter
            if filter_str:
                filters.append(f"({filter_str})")

            # 4. Freshness filter — only on the documents table, and only if
            # the table actually has the column (older LanceDB tables created
            # before this feature lack ``freshness_status``). We check the
            # schema defensively so this never breaks pre-existing tables.
            if (
                FRESHNESS_FILTER_ENABLED
                and table_name == "documents"
                and not include_stale
                and self._has_column(table, "freshness_status")
            ):
                filters.append("freshness_status == 'fresh'")

            # Combine all
            final_filter = " AND ".join(filters)

            if final_filter:
                search_query = search_query.where(final_filter)

            # Execute search
            if not PANDAS_AVAILABLE:
                logger.error("Pandas not available for search results")
                return []
            results = (
                search_query.to_pandas()
            )  # Changed from `search_results = results.to_pandas()`

            # Convert to list of dictionaries
            results_list = []
            for _, row in results.iterrows():
                try:
                    # Metadata is now a Struct (dict), no need to json.loads if it's already a dict
                    metadata = row["metadata"]
                    if isinstance(metadata, str):
                        metadata = json.loads(metadata)
                    elif metadata is None:
                        metadata = {}

                    result = {
                        "id": row["id"],
                        "text": row["text"],
                        "source": row["source"],
                        "metadata": metadata,
                        "created_at": row["created_at"],
                        "score": max(0.0, 1.0 - row.get("_distance", 2.0)),  # Clamp to [0,1]
                    }
                    # Ownership/freshness stamps, when the store carries
                    # them: lets a guarded caller re-assert that the prefilter
                    # returned only its own namespace rows. Additive — older
                    # tables simply omit them.
                    for extra in (
                            "user_id", "workspace_id", "freshness_status"):
                        if extra in results.columns:
                            result[extra] = row[extra]
                    results_list.append(result)
                except Exception as e:
                    logger.warning(f"Error parsing search result: {e}")
                    continue

            return results_list

        except Exception as e:
            # Schema-drift self-heal: an old table predating a newer writer's
            # extra_columns raises "No field named X" on prefilter queries —
            # add the column and retry ONCE (live 2026-09-07: episodes tables
            # without agent_id killed every agent-scoped episode recall). The
            # repair only returns True when it actually added the column, so
            # this cannot loop.
            if self._repair_missing_column(table_name, e):
                try:
                    return self.search(
                        table_name=table_name,
                        query=query,
                        user_id=user_id,
                        limit=limit,
                        filter_str=filter_str,
                        include_stale=include_stale,
                        raise_on_error=raise_on_error,
                        _query_embeddings=_query_embeddings,
                    )
                except Exception as retry_err:  # noqa: BLE001 — degrade, don't raise
                    logger.error(
                        f"Search retry after schema repair still failed in "
                        f"'{table_name}': {retry_err}"
                    )
            logger.error(f"Failed to search in '{table_name}': {e}")
            if raise_on_error:
                raise DocumentSearchUnavailable(
                    f"document search failed in {table_name!r}") from e
            return []

    def list_incomplete_chunk_families(self, table_name: str = "documents", limit: int = 10) -> list[Dict[str, Any]]:
        """Chunk families whose stored row count < their declared chunk_total
        (a writer died mid-family). Each hit carries the parent doc_id, the
        source label and the metadata external_id needed to re-download and
        re-ingest. Read-only scan; used by the sync loop's repair pass.
        """
        self._ensure_db()
        if self.db is None:
            return []
        try:
            df = self.get_table(table_name).to_pandas()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"list_incomplete_chunk_families: scan failed: {e}")
            return []

        families: Dict[str, Dict[str, Any]] = {}
        for rid, meta_raw, src in zip(
            df["id"].astype(str), df["metadata"], df["source"].astype(str)
        ):
            if "::c" not in rid:
                continue
            parent = rid.split("::c")[0]
            fam = families.setdefault(parent, {"stored": 0, "chunk_total": 0, "meta_raw": meta_raw, "source": src})
            fam["stored"] += 1
            if meta_raw:
                try:
                    m = json.loads(meta_raw)
                except (TypeError, ValueError):
                    continue
                ct = m.get("chunk_total")
                if isinstance(ct, int) and ct > fam["chunk_total"]:
                    fam["chunk_total"] = ct
                    fam["meta_raw"] = meta_raw

        out: List[Dict[str, Any]] = []
        for parent, fam in families.items():
            if fam["chunk_total"] and fam["stored"] < fam["chunk_total"]:
                try:
                    meta = json.loads(fam["meta_raw"]) if fam["meta_raw"] else {}
                except (TypeError, ValueError):
                    meta = {}
                out.append({
                    "parent": parent,
                    "stored": fam["stored"],
                    "expected": fam["chunk_total"],
                    "source": fam["source"],
                    "external_id": meta.get("external_id"),
                    "file_name": meta.get("file_name") or meta.get("title") or "",
                })
                if len(out) >= limit:
                    break
        return out

    def list_document_heads(self, table_name: str, limit: int = 200) -> list[dict[str, Any]]:
        """List lightweight heads ({id, metadata, created_at}) without vectors.

        Used by the Knowledge VFS to surface vector-only rows (no PG mirror)
        in ``ls`` output. Metadata is parsed like :meth:`get_document_by_id`.
        """
        self._ensure_db()
        if self.db is None:
            return []

        try:
            table = self.get_table(table_name)
            if table is None:
                return []
            df = table.to_arrow().select(["id", "metadata", "created_at"]).to_pandas()
            if df.empty:
                return []

            heads: list[dict[str, Any]] = []
            for _, row in df.head(limit).iterrows():
                metadata = row.get("metadata", {})
                if isinstance(metadata, str):
                    try:
                        metadata = json.loads(metadata)
                    except Exception:
                        metadata = {}
                elif metadata is None:
                    metadata = {}
                heads.append({
                    "id": row["id"],
                    "metadata": metadata,
                    "created_at": row.get("created_at", ""),
                })
            return heads
        except Exception as e:
            logger.error(f"Failed to list heads in '{table_name}': {e}")
            return []

    def list_document_heads_for_owner(
        self, table_name: str, *, user_id: str, workspace_id: str,
        limit: Union[int, None] = None, offset: int = 0,
        include_text: bool = True,
    ) -> dict[str, Any]:
        """List this exact owner's heads inside one explicitly named store.

        Guarded compatibility read for pre-repair uploads that live in the
        legacy ``default_shared`` namespace. The native Lance scan is filtered
        to ``user_id`` AND ``workspace_id`` BEFORE materialization, so another
        account's rows are never returned (and never loaded) by this call. It
        is not a general search/list widening: callers must supply both
        stamps and still re-check durable SQL ownership/freshness.

        ``limit``/``offset`` are applied by the native ordered scan, so a
        caller can walk this owner's heads in bounded batches instead of
        loading the whole legacy corpus. ``include_text=False`` omits the
        document body from the projection; the caller can then read only the
        few bodies it actually serves by id.

        Returns ``{"documents": [...], "total": n}``. A missing table or a
        table without the ownership columns is an honest empty result; real
        read failures propagate so the caller can refuse instead of claiming
        there is no legacy content.
        """
        self._ensure_db()
        if self.db is None:
            raise DocumentListingUnavailable(
                "LanceDB connection is unavailable")
        table = self.get_table(table_name)
        if table is None:
            return {"documents": [], "total": 0}
        if pa is None:
            raise DocumentListingUnavailable("pyarrow is unavailable")
        to_lance = getattr(table, "to_lance", None)
        if not callable(to_lance):
            raise DocumentListingUnavailable(
                "table does not expose the Lance dataset primitive")

        try:
            from lance.dataset import ColumnOrdering

            dataset = to_lance()
            names = set(dataset.schema.names)
            if not {"id", "user_id", "workspace_id"}.issubset(names):
                return {"documents": [], "total": 0}
            columns = [
                name for name in (
                    "id", "text", "metadata", "created_at",
                    "user_id", "workspace_id", "freshness_status",
                )
                if name in names and (include_text or name != "text")
            ]
            safe_user = str(user_id).replace("'", "''")
            safe_ws = str(workspace_id).replace("'", "''")
            filter_str = (
                f"user_id == '{safe_user}' AND workspace_id == '{safe_ws}'")
            total = int(dataset.count_rows(filter=filter_str))
            if total == 0:
                return {"documents": [], "total": 0}
            effective_limit = total if limit is None else min(
                int(limit), total)
            order_by = []
            if "created_at" in names:
                order_by.append(ColumnOrdering("created_at", False, False))
            order_by.append(ColumnOrdering("id", False, False))
            page = dataset.to_table(
                columns=columns,
                filter=filter_str,
                limit=effective_limit,
                offset=int(offset),
                order_by=order_by,
            )
            if not isinstance(page, pa.Table):
                raise DocumentListingUnavailable(
                    "native owner-filtered scan did not return an Arrow table")
        except DocumentListingUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 — caller must refuse, not guess
            raise DocumentListingUnavailable(
                f"owner-filtered document scan failed: {exc}") from exc

        documents: list[dict[str, Any]] = []
        for row in page.to_pylist():
            metadata = row.get("metadata", {})
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except Exception:
                    metadata = {}
            elif metadata is None:
                metadata = {}
            document = {
                "id": row.get("id"),
                "metadata": metadata,
                "created_at": row.get("created_at", ""),
                "text": row.get("text", ""),
            }
            for extra in ("user_id", "workspace_id", "freshness_status"):
                if extra in row:
                    document[extra] = row.get(extra)
            documents.append(document)
        return {"documents": documents, "total": total}

    def existing_document_ids(
        self, table_name: str, ids: list[str]
    ) -> set[str]:
        """Which of ``ids`` already exist in this store (id-projected only).

        Bounded keyed lookup used to dedupe a compatibility lane against the
        resolved canonical store: callers pass a small batch and learn which
        records are already canonical without loading any body or scanning
        the table. A missing table is an honest empty set; an unreadable store
        raises :class:`DocumentListingUnavailable` so the caller refuses
        instead of guessing that a duplicate is absent.
        """
        wanted = [str(item) for item in (ids or []) if str(item)]
        if not wanted:
            return set()
        self._ensure_db()
        if self.db is None:
            raise DocumentListingUnavailable(
                "LanceDB connection is unavailable")
        try:
            table = self.get_table(table_name)
        except Exception as exc:  # noqa: BLE001 — unreadable is not absence
            raise DocumentListingUnavailable(
                f"LanceDB table lookup failed for {table_name!r}") from exc
        if table is None:
            return set()
        if pa is None:
            raise DocumentListingUnavailable("pyarrow is unavailable")
        to_lance = getattr(table, "to_lance", None)
        if not callable(to_lance):
            raise DocumentListingUnavailable(
                "table does not expose the Lance dataset primitive")
        try:
            dataset = to_lance()
            if "id" not in set(dataset.schema.names):
                return set()
            safe_ids = ",".join(
                "'" + item.replace("'", "''") + "'" for item in wanted)
            page = dataset.to_table(
                columns=["id"], filter=f"id IN ({safe_ids})")
            if not isinstance(page, pa.Table):
                raise DocumentListingUnavailable(
                    "native id lookup did not return an Arrow table")
            return {
                str(value) for value in page.column("id").to_pylist()
                if value is not None
            }
        except DocumentListingUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 — caller must refuse, not guess
            raise DocumentListingUnavailable(
                f"native id lookup failed: {exc}") from exc

    def search_documents_for_owner(
        self, table_name: str, query: str, *, user_id: str,
        workspace_id: str, limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Nearest neighbours for this exact owner inside one named store.

        Guarded compatibility read for pre-repair uploads that live in the
        legacy ``default_shared`` namespace. Both stamps are required and are
        applied by the store BEFORE materialization, so another account's rows
        are never vector-matched or loaded. Callers must still re-check the
        durable SQL ownership, scope, freshness and revision of every hit.

        A missing table is an honest empty result (nothing was ever written
        there). A connection, embedding or scan failure raises
        :class:`DocumentSearchUnavailable` so the caller records an unavailable
        store instead of claiming the legacy corpus does not contain the query.
        """
        owner = str(user_id or "").strip()
        namespace = str(workspace_id or "").strip()
        if not owner or not namespace:
            raise DocumentSearchUnavailable(
                "owner-filtered search requires a user and workspace stamp")
        self._ensure_db()
        if self.db is None:
            raise DocumentSearchUnavailable(
                "LanceDB connection is unavailable")
        try:
            table = self.get_table(table_name)
        except Exception as exc:  # noqa: BLE001 — unreadable is not absence
            raise DocumentSearchUnavailable(
                f"LanceDB table lookup failed for {table_name!r}") from exc
        if table is None:
            return []

        safe_ws = namespace.replace("'", "''")
        return self.search(
            table_name,
            query,
            user_id=owner,
            limit=limit,
            filter_str=f"workspace_id == '{safe_ws}'",
            raise_on_error=True,
        )

    def get_document_by_id(self, table_name: str, doc_id: str) -> Union[dict[str, Any], None]:
        """Retrieve a single document by ID"""
        self._ensure_db()
        if self.db is None:
            return None

        try:
            table = self.get_table(table_name)
            if table is None:
                return None

            # Arrow filter, NOT table.search(): this is a point lookup —
            # routing it through the kNN query builder can bind the embedding
            # machinery (seconds per call, or a hang when no client is
            # configured) and never needs the vector column anyway.
            # SECURITY: pc.equal is a parameterized comparison — values are
            # matched as-is, so the old SQL-style quote-doubling must NOT be
            # applied here (it would make a quoted doc_id unmatchable).
            import pyarrow.compute as _pc

            arrow = table.to_arrow()
            available = set(arrow.column_names)
            projection = [
                name for name in (
                    "id", "text", "source", "metadata", "created_at",
                    # Ownership/freshness evidence used by the guarded
                    # legacy-store compatibility read. Additive: tables
                    # written before these columns existed simply omit them.
                    "user_id", "workspace_id", "freshness_status",
                )
                if name in available
            ]
            arrow = arrow.select(projection)
            rows = arrow.filter(_pc.equal(arrow.column("id"), str(doc_id))).to_pylist()

            if not rows:
                return None

            row = rows[0]
            metadata = row.get("metadata", {})
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except Exception:                     metadata = {}
            elif metadata is None:
                metadata = {}

            document = {
                "id": row["id"],
                "text": row["text"],
                "source": row.get("source", ""),
                "metadata": metadata,
                "created_at": row.get("created_at", ""),
                "vector": [],
            }
            for extra in ("user_id", "workspace_id", "freshness_status"):
                if extra in row:
                    document[extra] = row.get(extra)
            return document
        except Exception as e:
            logger.error(f"Failed to get document {doc_id}: {e}")
            return None

    def get_document_ids_by_prefix(self, table_name: str, prefix: str) -> list[str]:
        """All row ids whose id starts with ``prefix``.

        Chunk families ({doc_id}::c0, ::c1, …) need family-wide deletes on
        re-ingest; id equality alone can't find them. Small tables — full
        scan is fine (documents ≈ thousands of rows).
        """
        self._ensure_db()
        if self.db is None:
            return []
        try:
            table = self.get_table(table_name)
            if table is None:
                return []
            ids = table.to_arrow().column("id").to_pylist()
            return [str(i) for i in ids if str(i).startswith(prefix)]
        except Exception as e:
            logger.error(f"Failed to list ids by prefix in '{table_name}': {e}")
            return []

    def count_document_rows_by_id(self, table_name: str, doc_id: str) -> int:
        """Count rows whose id equals ``doc_id`` exactly.

        ``delete_documents_by_id`` removes every append-only version of a
        document id, so a presence check (``get_document_by_id``) cannot tell
        one row from five. The verified-delete receipt records exact pre/post
        counts. Returns ``-1`` when the table could not be read, which is a
        different fact from "zero rows" and must not be reported as absence.
        """
        self._ensure_db()
        if self.db is None:
            return -1
        try:
            table = self.get_table(table_name)
            if table is None:
                return 0
            import pyarrow as _pa
            import pyarrow.compute as _pc

            column = table.to_arrow().column("id")
            mask = _pc.equal(column, str(doc_id))
            return int(_pc.sum(_pc.cast(mask, _pa.int64())).as_py() or 0)
        except Exception as e:
            logger.error(
                f"Failed to count document {doc_id} in '{table_name}': {e}")
            return -1

    def count_document_rows_by_prefix(self, table_name: str, id_prefix: str) -> int:
        """Count rows whose id starts with ``id_prefix`` (chunk family).

        Same availability contract as ``count_document_rows_by_id``: ``-1``
        means the count is unknown, never "the family is gone".
        """
        self._ensure_db()
        if self.db is None:
            return -1
        try:
            table = self.get_table(table_name)
            if table is None:
                return 0
            import pyarrow as _pa
            import pyarrow.compute as _pc

            column = table.to_arrow().column("id")
            mask = _pc.starts_with(column, pattern=str(id_prefix))
            return int(_pc.sum(_pc.cast(mask, _pa.int64())).as_py() or 0)
        except Exception as e:
            logger.error(
                f"Failed to count documents by prefix {id_prefix} in "
                f"'{table_name}': {e}")
            return -1

    def delete_documents_by_id(self, table_name: str, doc_id: str) -> bool:
        """Delete ALL rows whose id equals ``doc_id`` from a table.

        LanceDB ``table.add`` is append-only, so re-ingesting the same doc_id
        (fact versioning, re-uploads) leaves multiple rows — this removes
        every version. Returns True if the delete call succeeded (including
        zero matches); False on error. Call from a worker thread when the
        table's embedding path may be touched.
        """
        self._ensure_db()
        if self.db is None:
            return False

        try:
            with self._write_guard(table_name):
                # Delete against the table that is live NOW: a re-embed swap
                # replaces the dataset with one commit, so a handle resolved
                # before the lock could delete from the old version and leave
                # the row resurrected in the migrated table.
                table = self._resolve_table_for_write(table_name)
                if table is None:
                    return False
                safe_doc_id = str(doc_id).replace("'", "''")
                table.delete(f"id = '{safe_doc_id}'")
            return True
        except Exception as e:
            logger.error(f"Failed to delete document {doc_id} from '{table_name}': {e}")
            return False

    def delete_documents_by_prefix(self, table_name: str, id_prefix: str) -> bool:
        """Delete all rows whose id starts with ``id_prefix`` — ONE predicate
        delete, one transaction.

        The per-id loop this replaces (chunk families: {doc}::c0..c3400) cost
        a separate table rewrite per id — ~3.4k transactions, observed at
        25-90+ minutes under concurrent-writer contention before a re-ingest
        could even start adding rows (live 2026-09-04, Consolidated Price
        List 2019.xlsx ev4 refresh). """
        self._ensure_db()
        if self.db is None:
            return False

        try:
            with self._write_guard(table_name):
                table = self._resolve_table_for_write(table_name)
                if table is None:
                    return False
                safe_prefix = str(id_prefix).replace("\\", "\\\\").replace("'", "''").replace("%", "\\%").replace("_", "\\_")
                table.delete(f"id LIKE '{safe_prefix}%'")
            return True
        except Exception as e:
            logger.error(f"Failed to delete documents by prefix {id_prefix} from '{table_name}': {e}")
            return False

    def delete_rows_by_filter(self, table_name: str, filter_expr: str) -> bool:
        """Delete rows matching a LanceDB predicate under the write lock.

        For callers that mutate a handler-owned table directly (formula cards,
        app records) instead of going through ``add_document``. Holding the
        per-table lock and resolving the table inside it is what keeps a
        concurrent re-embed migration from replacing the table after the
        delete and resurrecting the deleted rows.
        """
        self._ensure_db()
        if self.db is None:
            return False
        try:
            with self._write_guard(table_name):
                table = self._resolve_table_for_write(table_name)
                if table is None:
                    return False
                table.delete(filter_expr)
            return True
        except Exception as e:
            logger.error(f"Failed to delete rows from '{table_name}': {e}")
            return False

    def list_business_fact_rows(self, *, limit: int, status=None, domain=None) -> list[dict[str, Any]]:
        self._ensure_db()
        if self.db is None:
            raise DocumentListingUnavailable

        table = self.get_table("business_facts")
        if table is None:
            return []

        rows: list[dict[str, Any]] = []
        if limit <= 0:
            return rows

        escaped_workspace_id = str(self.workspace_id).replace("'", "''")
        scanner = table.to_lance().scanner(
            columns=["metadata", "created_at"],
            filter=f"workspace_id = '{escaped_workspace_id}'",
            batch_size=256,
        )

        for batch in scanner.to_batches():
            for item in batch.to_pylist():
                try:
                    meta = json.loads(item.get("metadata"))
                except (TypeError, ValueError):
                    continue

                if not isinstance(meta, dict):
                    continue
                if not meta.get("id") or not meta.get("fact"):
                    continue

                if status is not None:
                    if meta.get("verification_status") != status:
                        continue
                elif meta.get("verification_status") == "deleted":
                    continue

                if domain is not None and (meta.get("domain") or "general") != domain:
                    continue

                meta["domain"] = meta.get("domain") or "general"
                rows.append({"metadata": meta, "created_at": item.get("created_at")})
                if len(rows) >= limit:
                    return rows

        return rows

    def list_documents(
        self, table_name: str, limit: int = 20, offset: int = 0
    ) -> list[dict[str, Any]]:
        """List documents (recent first) with global deterministic ordering.

        Ordering contract: ``created_at`` descending, then the opaque ``id``
        descending as a deterministic tie-break. The query orders the *whole*
        table through Lance's projected native scan before applying
        ``limit``/``offset``; it never fetches the vector column and never
        slices a locally fetched prefix.

        Raises :class:`DocumentListingUnavailable` when the native ordered scan
        cannot be produced. It never falls back to a known-incomplete prefix
        sort: a caller must either surface unavailability or use an explicit,
        complete mechanism.

        There is no snapshot guarantee across concurrent writes: ``count`` and
        the page read are separate native scans.
        """
        page = self.list_documents_page(table_name, limit=limit, offset=offset)
        return page["documents"]

    def list_documents_page(
        self, table_name: str, limit: int = 20, offset: int = 0
    ) -> dict[str, Any]:
        """Return one strict, globally ordered page plus truthful metadata.

        A missing/empty table is a valid empty library. A present table whose
        native ordering/count cannot be produced raises
        :class:`DocumentListingUnavailable`; it is never reported as an empty
        success. ``has_more`` is only true when at least one row was returned,
        so ``next_offset`` always advances (no self-loop).
        """
        self._ensure_db()
        if self.db is None:
            raise DocumentListingUnavailable("LanceDB connection is unavailable")

        try:
            table = self.get_table(table_name)
        except Exception as exc:  # noqa: BLE001
            raise DocumentListingUnavailable(
                f"LanceDB table lookup failed for {table_name!r}"
            ) from exc

        if table is None:
            return {
                "documents": [],
                "total": 0,
                "count": 0,
                "has_more": False,
                "next_offset": None,
                "previous_offset": None,
                "ordering": "created_at_desc,id_desc",
            }

        try:
            total_raw = table.count_rows()
        except Exception as exc:  # noqa: BLE001
            raise DocumentListingUnavailable(
                f"LanceDB count failed for {table_name!r}"
            ) from exc
        if not isinstance(total_raw, (int, bool)):
            raise DocumentListingUnavailable(
                f"LanceDB count returned a non-integer for {table_name!r}"
            )
        total = int(total_raw)

        df = self._ordered_documents_frame(table, limit=limit, offset=offset)
        documents = self._documents_from_frame(df)
        count = len(documents)
        has_more = count > 0 and (offset + count) < total
        next_offset = (offset + count) if has_more else None
        previous_offset = max(0, offset - limit) if offset > 0 else None
        return {
            "documents": documents,
            "total": total,
            "count": count,
            "has_more": has_more,
            "next_offset": next_offset,
            "previous_offset": previous_offset,
            "stale_page": count == 0 and offset < total,
            "ordering": "created_at_desc,id_desc",
        }

    def _ordered_documents_frame(
        self, table: Any, limit: int, offset: int
    ):
        """Projected, globally ordered page via the installed Lance SDK.

        ``LanceDataset.to_table(..., order_by=[ColumnOrdering(...)])`` applies
        the ordering before ``offset``/``limit`` at scan level, and the vector
        column is not projected. Any unsupported/error path raises
        :class:`DocumentListingUnavailable`; there is deliberately no
        incomplete prefix-sort fallback.
        """
        if pa is None:
            raise DocumentListingUnavailable("pyarrow is unavailable")
        to_lance = getattr(table, "to_lance", None)
        if not callable(to_lance):
            raise DocumentListingUnavailable(
                "table does not expose the Lance dataset primitive"
            )
        try:
            from lance.dataset import ColumnOrdering

            dataset = to_lance()
            names = set(dataset.schema.names)
            columns = [
                name for name in ("id", "text", "source", "metadata", "created_at")
                if name in names
            ]
            if not columns or "id" not in names:
                raise DocumentListingUnavailable(
                    "documents table is missing the id column"
                )
            order_by = []
            if "created_at" in names:
                order_by.append(ColumnOrdering("created_at", False, False))
            order_by.append(ColumnOrdering("id", False, False))
            page = dataset.to_table(
                columns=columns,
                limit=limit,
                offset=offset,
                order_by=order_by,
            )
            if not isinstance(page, pa.Table):
                raise DocumentListingUnavailable(
                    "native ordered scan did not return an Arrow table"
                )
            return page.to_pandas()
        except DocumentListingUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise DocumentListingUnavailable(
                f"native ordered document scan failed: {exc}"
            ) from exc

    def _documents_from_frame(self, df) -> list[dict[str, Any]]:
        if df is None or df.empty:
            return []
        documents = []
        for _, row in df.iterrows():
            metadata = row.get("metadata", {})
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except Exception:
                    metadata = {}
            elif metadata is None:
                metadata = {}
            documents.append(
                {
                    "id": row["id"],
                    "title": metadata.get("title") or row.get("source") or "Untitled",
                    "text_preview": (row.get("text") or "")[:200],
                    "metadata": metadata,
                    "created_at": row.get("created_at", ""),
                }
            )
        return documents

    def count_documents(self, table_name: str) -> int:
        """Return the table's native row count without loading documents.

        Raises :class:`DocumentListingUnavailable` when the count cannot be
        produced; it never reports a failed count as an empty library.
        """
        self._ensure_db()
        if self.db is None:
            raise DocumentListingUnavailable("LanceDB connection is unavailable")
        try:
            table = self.get_table(table_name)
        except Exception as exc:  # noqa: BLE001
            raise DocumentListingUnavailable(
                f"LanceDB table lookup failed for {table_name!r}"
            ) from exc
        if table is None:
            return 0
        try:
            total = table.count_rows()
        except Exception as exc:  # noqa: BLE001
            raise DocumentListingUnavailable(
                f"LanceDB count failed for {table_name!r}"
            ) from exc
        if not isinstance(total, (int, bool)):
            raise DocumentListingUnavailable(
                f"LanceDB count returned a non-integer for {table_name!r}"
            )
        return int(total)


    def query_knowledge_graph(
        self,
        query: str,
        user_id: str = None,
        limit: int = 20,
        exclude_source_doc_ids: Union[set[str], None] = None,
    ) -> list[dict[str, Any]]:
        """Search the knowledge graph using semantic similarity on relationship descriptions.

        ``exclude_source_doc_ids`` hides edges whose origin document has gone
        stale/superseded/removed — the freshness cascade for this LanceDB edge
        store. Callers pass the set of IngestedDocument ids that are currently
        non-fresh; edges whose ``metadata.doc_id`` is in that set are filtered
        out after the vector search. See core/doc_freshness_service.py.

        NOTE: GraphRAG proper lives in PostgreSQL (graph_nodes/graph_edges),
        which carries provenance in ``properties->>'doc_id'`` and is cascaded
        separately via the freshness service's Postgres path.
        """
        results = self.search("knowledge_graph", query, limit=limit)
        if not exclude_source_doc_ids:
            return results
        excluded = {str(x) for x in exclude_source_doc_ids}
        out = []
        for r in results:
            meta = r.get("metadata") or {}
            src = meta.get("doc_id") if isinstance(meta, dict) else None
            if src and str(src) in excluded:
                continue
            out.append(r)
        return out

    def seed_mock_data(self, documents: list[dict[str, Any]]) -> int:
        """Seed mock data for validation"""
        return self.add_documents_batch("documents", documents)

    # ========================================================================
    # Dual Vector Storage Methods (NEW - Phase 4)
    # ========================================================================

    async def add_embedding(
        self,
        table_name: str,
        episode_id: str,
        vector: list[float],
        vector_column: str = "vector",
        metadata: Union[dict[str, Any], None] = None,
    ) -> bool:
        """
        Add embedding to specified vector column.

        Args:
            table_name: Name of the table
            episode_id: Episode/document ID
            vector: Embedding vector
            vector_column: "vector" (1024-dim ST) or "vector_fastembed" (384-dim FastEmbed)
            metadata: Optional metadata dictionary

        Returns:
            True if successful

        Raises:
            ValueError: If dimension mismatch
        """
        self._ensure_db()
        if self.db is None:
            logger.error("LanceDB not initialized")
            return False

        try:
            # Validate dimension
            expected_dim = self.vector_columns.get(vector_column)
            if expected_dim is None:
                raise ValueError(
                    f"Unknown vector column: '{vector_column}'. "
                    f"Valid options: {list(self.vector_columns.keys())}"
                )

            if len(vector) != expected_dim:
                raise ValueError(
                    f"Dimension mismatch for column '{vector_column}': "
                    f"expected {expected_dim}, got {len(vector)}"
                )

            # Create record
            record = {
                "id": episode_id,
                "user_id": metadata.get("user_id", "default") if metadata else "default",
                "workspace_id": self.workspace_id,
                "text": metadata.get("text", "") if metadata else "",
                "source": metadata.get("source", "episode") if metadata else "episode",
                "metadata": json.dumps(metadata) if metadata else "{}",
                "created_at": datetime.now(timezone.utc).isoformat(),
                vector_column: vector,  # Add to specified vector column
            }

            # Add to table — resolve inside the per-table write lock so a
            # concurrent re-embed swap cannot replace the dataset first.
            with self._write_guard(table_name):
                table = self._resolve_table_for_write(table_name, dual_vector=True)
                if table is None:
                    logger.error(f"Failed to create table '{table_name}'")
                    return False
                self._add_with_retry(table, [record])
            logger.debug(
                f"Added embedding to '{table_name}' (column: {vector_column}, "
                f"dim: {len(vector)}, episode: {episode_id})"
            )
            return True

        except ValueError as ve:
            logger.error(f"Validation error: {ve}")
            raise
        except Exception as e:
            logger.error(f"Failed to add embedding: {e}")
            return False

    async def similarity_search(
        self,
        table_name: str,
        vector: list[float],
        vector_column: str = "vector",
        top_k: int = 10,
        agent_id: Union[str, None] = None,
    ) -> list[dict[str, Any]]:
        """
        Search specified vector column for similar vectors.

        Args:
            table_name: Name of the table
            vector: Query vector
            vector_column: "vector" (ST) or "vector_fastembed" (FastEmbed)
            top_k: Number of results to return
            agent_id: Optional agent filter

        Returns:
            List of results with episode_id and score

        Raises:
            ValueError: If dimension mismatch
        """
        self._ensure_db()
        if self.db is None:
            logger.error("LanceDB not initialized")
            return []

        try:
            # Validate dimension
            expected_dim = self.vector_columns.get(vector_column)
            if expected_dim is None:
                raise ValueError(
                    f"Unknown vector column: '{vector_column}'. "
                    f"Valid options: {list(self.vector_columns.keys())}"
                )

            if len(vector) != expected_dim:
                raise ValueError(
                    f"Dimension mismatch for column '{vector_column}': "
                    f"expected {expected_dim}, got {len(vector)}"
                )

            # Get table
            table = self.get_table(table_name)
            if table is None:
                logger.warning(f"Table '{table_name}' not found")
                return []

            # Search
            results = table.search(vector).limit(top_k).to_pandas()

            # Convert to list of dictionaries
            results_list = []
            for _, row in results.iterrows():
                try:
                    result = {
                        "episode_id": row.get("id", row.get("episode_id", "")),
                        "score": 1.0 - row.get("_distance", 0.0),  # Convert distance to similarity
                        "vector_column": vector_column,  # Tag results with source column
                        "_distance": row.get("_distance", 0.0),
                    }
                    results_list.append(result)
                except Exception as e:
                    logger.warning(f"Error parsing search result: {e}")
                    continue

            logger.debug(
                f"Similarity search on '{table_name}' (column: {vector_column}, "
                f"results: {len(results_list)})"
            )
            return results_list

        except ValueError as ve:
            logger.error(f"Validation error: {ve}")
            raise
        except Exception as e:
            logger.error(f"Failed to search '{table_name}': {e}")
            return []

    async def get_embedding(
        self, table_name: str, episode_id: str, vector_column: str = "vector"
    ) -> Union[list[float], None]:
        """
        Get embedding for a specific episode from specified column.

        Args:
            table_name: Name of the table
            episode_id: Episode ID
            vector_column: "vector" or "vector_fastembed"

        Returns:
            Embedding vector or None if not found
        """
        self._ensure_db()
        if self.db is None:
            logger.error("LanceDB not initialized")
            return None

        try:
            table = self.get_table(table_name)
            if table is None:
                return None

            # Query by ID (escape single quotes to prevent filter injection,
            # matching get_document_by_id)
            safe_episode_id = str(episode_id).replace("'", "''")
            results = (
                table.search()
                .where(f"id == '{safe_episode_id}'")
                .limit(1)
                .to_pandas()
            )

            if results.empty:
                return None

            # Extract vector from specified column
            vector = results.iloc[0].get(vector_column)
            if vector is not None:
                return vector.tolist() if hasattr(vector, "tolist") else vector

            return None

        except Exception as e:
            logger.error(f"Failed to get embedding for {episode_id}: {e}")
            return None


# Chat History Extension for LanceDBHandler
class ChatHistoryManager:
    """Manages chat history using LanceDB for semantic search"""

    def __init__(self, lancedb_handler: LanceDBHandler):
        self.db = lancedb_handler
        self.table_name = "chat_messages"
        self._ensure_table()

    def _ensure_table(self):
        """Ensure chat_messages table exists"""
        if self.db.db is None:
            logger.warning("LanceDB not initialized, chat history disabled")
            return

        try:
            # Create table if it doesn't exist
            if self.table_name not in self.db.db.table_names():
                self.db.create_table(self.table_name)
                logger.info("Created chat_messages table")
        except Exception as e:
            logger.error(f"Failed to ensure chat_messages table: {e}")

    def save_message(
        self,
        session_id: str,
        user_id: str,
        role: str,  # "user" or "assistant"
        content: str,
        metadata: dict[str, Any] = None,
    ) -> bool:
        """
        Save a chat message with automatic embedding.

        metadata can include:
        - intent: str
        - entities: dict (workflow_ids, task_ids, etc.)
        - workflow_id: str
        - task_id: str
        - schedule_id: str
        """
        if self.db.db is None:
            logger.error("save_message: DB is None")
            return False

        try:
            logger.info(f"save_message: Saving {role} message for session {session_id}")
            # Prepare metadata
            msg_metadata = metadata or {}
            msg_metadata.update({"session_id": session_id, "user_id": user_id, "role": role})

            # Create unique message ID
            message_id = f"{session_id}_{datetime.now(timezone.utc).timestamp()}"

            # Save using existing add_document method
            success = self.db.add_document(
                table_name=self.table_name,
                text=content,
                source=f"chat_{role}",
                metadata=msg_metadata,
                doc_id=message_id,
            )

            if success:
                logger.debug(f"Saved chat message: {message_id}")
            return success

        except Exception as e:
            logger.error(f"Failed to save chat message: {e}")
            return False

    @staticmethod
    def _escape_like(value: str) -> str:
        """Escape a value for safe interpolation into a LanceDB LIKE filter.

        Prevents filter-syntax injection / broken filters when the value (e.g. a
        session_id) contains a quote or %/_ wildcard char. ``%`` and ``_`` are
        escaped so they match literally inside a LIKE clause (otherwise a
        session_id like ``abc_1`` would match ``abcX1`` and leak cross-session
        results through the substring pre-filter).
        """
        # Backslash FIRST so we don't double-escape the escapes we add below.
        return (
            str(value)
            .replace("\\", "\\\\")
            .replace("'", "''")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )

    def get_session_history(self, session_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """
        Retrieve recent messages from a session (chronological order).

        Returns list of messages with:
        - id, text, source, role, created_at, metadata
        """
        if self.db is None or self.db.db is None:
            return []

        try:
            table = self.db.get_table(self.table_name)
            if table is None:
                return []

            # LanceDB has no built-in chronological ordering, so we fetch and
            # sort in memory. The previous `.limit(limit * 2)` fetched an
            # arbitrary (insertion-order) slice and could MISS the newest
            # messages for long sessions — returning a stale window. Fetch a
            # generous bounded window so the in-memory sort + slice actually
            # sees the recent messages.
            if not PANDAS_AVAILABLE:
                logger.error("Pandas not available for session history")
                return []
            safe_sid = self._escape_like(session_id)
            # Fetch a wide window (capped) so we capture the newest messages.
            fetch_window = max(limit * 10, 200)
            results = (
                table.search().where(f"metadata LIKE '%{safe_sid}%'").limit(fetch_window).to_pandas()
            )

            # Parse and filter
            messages = []
            for _, row in results.iterrows():
                try:
                    metadata = row["metadata"]
                    if isinstance(metadata, str):
                        metadata = json.loads(metadata)
                    elif metadata is None:
                        metadata = {}

                    # Exact session_id match (the LIKE filter is a substring
                    # pre-filter; this guards against session_id prefixes
                    # colliding, e.g. 'abc' matching 'abcdef').
                    if metadata.get("session_id") == session_id:
                        messages.append(
                            {
                                "id": row["id"],
                                "text": row["text"],
                                "role": metadata.get("role", "unknown"),
                                "created_at": row["created_at"],
                                "metadata": metadata,
                            }
                        )
                except Exception as e:
                    logger.warning(f"Error parsing message: {e}")
                    continue

            # Sort by created_at (oldest→newest), then take the newest `limit`.
            messages.sort(key=lambda x: x["created_at"])

            return messages[-limit:]  # most recent

        except Exception as e:
            logger.error(f"Failed to get session history: {e}")
            return []

    def search_relevant_context(
        self, query: str, session_id: str = None, limit: int = 5
    ) -> list[dict[str, Any]]:
        """
        Find semantically similar messages using vector search.

        If session_id provided, search within that session only.
        Otherwise, search across all sessions.
        """
        if self.db is None or self.db.db is None:
            return []

        try:
            # Use existing search method
            filter_expr = None
            if session_id:
                # Escape to avoid filter injection / broken filters on session
                # IDs containing quotes. The LIKE is a substring pre-filter; the
                # exact-match post-filter below prevents cross-session leakage
                # (e.g. 'abc' matching 'abcdef') that would inject another
                # session's context into the prompt.
                safe_sid = self._escape_like(session_id)
                filter_expr = f"metadata LIKE '%{safe_sid}%'"

            results = self.db.search(
                table_name=self.table_name, query=query, limit=limit, filter_str=filter_expr
            )

            # Exact session_id post-filter: the LIKE pre-filter is substring, so
            # without this, prefix-colliding sessions leak into recall.
            if session_id and results:
                results = [
                    r for r in results
                    if isinstance(r, dict)
                    and isinstance(r.get("metadata"), dict)
                    and r["metadata"].get("session_id") == session_id
                ]

            return results

        except Exception as e:
            logger.error(f"Failed to search relevant context: {e}")
            return []

    def get_entity_mentions(
        self,
        entity_type: str,  # "workflow_id", "task_id", "schedule_id"
        entity_id: str,
        session_id: str = None,
    ) -> list[dict[str, Any]]:
        """
        Find all messages mentioning a specific entity.
        """
        if self.db is None or self.db.db is None:
            return []

        try:
            table = self.db.get_table(self.table_name)
            if not table:
                return []

            # Search for entity_id in metadata (escape to avoid filter injection).
            filter_expr = f"metadata LIKE '%{self._escape_like(entity_id)}%'"
            if not PANDAS_AVAILABLE:
                logger.error("Pandas not available for entity mentions")
                return []
            results = table.search().where(filter_expr).limit(50).to_pandas()

            # Parse and filter
            messages = []
            for _, row in results.iterrows():
                try:
                    metadata = json.loads(row["metadata"]) if row["metadata"] else {}

                    # Check if this message mentions the entity
                    if metadata.get(entity_type) == entity_id:
                        # Filter by session if provided
                        if session_id is None or metadata.get("session_id") == session_id:
                            messages.append(
                                {
                                    "id": row["id"],
                                    "text": row["text"],
                                    "role": metadata.get("role"),
                                    "created_at": row["created_at"],
                                    "metadata": metadata,
                                }
                            )
                except Exception as e:
                    logger.warning(f"Error parsing message: {e}")
                    continue

            # Sort by created_at
            messages.sort(key=lambda x: x["created_at"])
            return messages

        except Exception as e:
            logger.error(f"Failed to get entity mentions: {e}")
            return []


# Handle multiple handlers (one per workspace) for physical isolation
_workspace_handlers: dict[str, "LanceDBHandler"] = {}


def get_lancedb_handler(
    workspace_id: Union[str, None] = None,
    tenant_id: Union[str, None] = None,
    db: Any = None,  # SQLAlchemy session for BYOK key lookup
) -> "LanceDBHandler":
    """
    Get or create a LanceDBHandler instance for a specific workspace.

    Args:
        workspace_id: Workspace ID for physical data isolation
        tenant_id: Tenant ID for BYOK key lookup (required for embeddings)
        db: Optional SQLAlchemy session (NOTE: when provided, handler is NOT cached
            to prevent connection leaks - sessions must be short-lived)

    Provides physical data isolation by using separate directories.

    Connection Leak Prevention (Issue #7488074293):
    Handlers with a db session are NOT cached because SQLAlchemy sessions should
    be short-lived. Storing them in the global cache causes connection leaks.
    """
    ws_id = workspace_id or "default_shared"

    # 🔴 CRITICAL: Don't cache handlers when db session is passed
    # SQLAlchemy sessions must be short-lived. Caching them causes connection leaks.
    if db is not None:
        base_uri = os.getenv("LANCEDB_URI_BASE", "./data/atom_memory")
        ws_path = os.path.join(base_uri, ws_id)
        return LanceDBHandler(
            db_path=ws_path, workspace_id=ws_id, tenant_id=tenant_id, db=db
        )

    # Cache only when no db session provided (safe to cache long-term)
    if ws_id not in _workspace_handlers:
        # Determine isolated path
        base_uri = os.getenv("LANCEDB_URI_BASE", "./data/atom_memory")
        ws_path = os.path.join(base_uri, ws_id)

        logger.info(f"Creating isolated LanceDBHandler for workspace: {ws_id} at {ws_path}")
        _workspace_handlers[ws_id] = LanceDBHandler(
            db_path=ws_path, workspace_id=ws_id, tenant_id=tenant_id, db=db
        )

    return _workspace_handlers[ws_id]


# Legacy instance for backward compatibility (points to default)
lancedb_handler = get_lancedb_handler()

# Global chat history manager (uses default handler for now, should ideally be workspace-aware)
chat_history_manager = ChatHistoryManager(lancedb_handler)


def get_chat_history_manager(workspace_id: Union[str, None] = None) -> ChatHistoryManager:
    """Get workspace-aware chat history manager instance"""
    handler = get_lancedb_handler(workspace_id)
    return ChatHistoryManager(handler)


# Global chat context manager helper
def get_chat_context_manager(workspace_id: Union[str, None] = None) -> "ChatContextManager":
    """Get workspace-aware chat context manager instance"""
    from core.chat_context_manager import ChatContextManager

    handler = get_lancedb_handler(workspace_id)
    return ChatContextManager(handler)


# Utility functions
def embed_documents_batch(
    texts: list[str], model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
) -> Union[Any, None]:
    """Embed a batch of texts"""
    if not SENTENCE_TRANSFORMERS_AVAILABLE:
        return None

    try:
        from sentence_transformers import SentenceTransformer

        embedder = SentenceTransformer(model_name)
        if NUMPY_AVAILABLE:
            embeddings = embedder.encode(texts, convert_to_numpy=True)
        else:
            embeddings = embedder.encode(texts, convert_to_numpy=False)
        return embeddings
    except Exception as e:
        logger.error(f"Failed to embed batch texts: {e}")
        return None


def create_memory_schema(vector_size: int = 384) -> dict[str, Any]:
    """Create standard memory schema for ATOM"""
    try:
        from lancedb.pydantic import Vector

        vector_type: Any = Vector(vector_size)
    except ImportError:
        # LanceDB unavailable (e.g. minimal install): fall back to a plain
        # float-list annotation so callers still get a usable schema dict.
        vector_type = List[float]

    return {
        "id": str,
        "text": str,
        "source": str,
        "metadata": str,  # JSON string
        "created_at": str,
        "vector": vector_type,
    }
