"""
Episode Segmentation Service

Automatically segments agent interactions into coherent episodes using:
- Time gap detection (30-minute threshold)
- Topic change detection (semantic similarity < 0.75)
- Task completion detection

Archives episodes to LanceDB for semantic search.
"""

from datetime import datetime, timedelta, timezone
import asyncio
import hashlib
import logging
import os
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
import uuid
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.database import get_db_session
from core.lancedb_handler import get_lancedb_handler
from core.models import (
    AgentEpisode,
    AgentExecution,
    AgentFeedback,
    AgentRegistry,
    AgentStatus,
    CanvasAudit,
    ChatMessage,
    ChatSession,
    EpisodeSegment,
    SupervisionSession,
    User,
)
from core.llm.canvas_summary_service import CanvasSummaryService
from core.llm_service import LLMService

logger = logging.getLogger(__name__)


# Data classes for property testing support
from typing import NamedTuple


class SegmentationResult(NamedTuple):
    """Result of episode segmentation"""
    episodes: List[Any]
    segment_count: int
    time_gaps_found: int
    topic_changes_found: int


class SegmentationBoundary(NamedTuple):
    """Boundary between episodes"""
    boundary_id: str
    timestamp: datetime
    boundary_type: str  # 'time_gap', 'topic_change', 'task_completion'

# Configuration
TIME_GAP_THRESHOLD_MINUTES = 30
SEMANTIC_SIMILARITY_THRESHOLD = 0.75


def _as_utc(value: Any) -> Optional[datetime]:
    """Normalize a persisted timestamp for safe cross-dialect comparison."""
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _persisted_session_identity(execution: AgentExecution) -> Optional[str]:
    """Return the exact chat-session binding stored on an execution, if any.

    The canonical chat execution writer already stamps
    ``metadata_json["session_id"]``. GenericAgent uses the same convention, so
    this is the durable receipt identity recall can trust.
    """
    metadata = getattr(execution, "metadata_json", None)
    if not isinstance(metadata, dict):
        return None
    value = metadata.get("session_id")
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _select_session_executions(
    executions: List[AgentExecution],
    session_id: str,
    last_message_time: Optional[datetime] = None,
) -> List[AgentExecution]:
    """Bind executions to one chat session without same-agent time guessing.

    An explicitly persisted ``metadata_json.session_id`` is authoritative: a
    matching run is included even when its row was first written at completion
    (after the last chat message), and a run bound to another session is
    excluded even when its timestamps overlap. Rows written before session
    affinity was persisted keep the legacy same-agent time-window behavior.
    """
    target = str(session_id)
    cutoff = _as_utc(last_message_time)
    selected: List[AgentExecution] = []
    for execution in executions:
        bound = _persisted_session_identity(execution)
        if bound is not None:
            if bound == target:
                selected.append(execution)
            continue
        started = _as_utc(getattr(execution, "started_at", None))
        if cutoff is not None and started is not None and started > cutoff:
            continue
        selected.append(execution)
    return selected


class EpisodeBoundaryDetector:
    """Detects episode boundaries using multiple signals"""

    def __init__(self, lancedb_handler):
        self.db = lancedb_handler

    def detect_time_gap(self, messages: List[ChatMessage]) -> List[int]:
        """
        Detect time gaps > threshold between messages.

        CRITICAL: Uses EXCLUSIVE boundary (>) not inclusive (>=).
        Gap of exactly threshold minutes does NOT trigger new segment.
        This ensures proper episode separation for memory integrity.
        """
        gaps = []
        for i in range(1, len(messages)):
            prev_time = messages[i-1].created_at
            curr_time = messages[i].created_at
            gap_minutes = (curr_time - prev_time).total_seconds() / 60

            if gap_minutes > TIME_GAP_THRESHOLD_MINUTES:
                gaps.append(i)

        return gaps

    def detect_topic_changes(self, messages: List[ChatMessage]) -> List[int]:
        """
        Detect topic changes using semantic similarity.

        Uses embeddings when available, falls back to keyword-based
        similarity calculation when embeddings fail.
        """
        if not self.db or len(messages) < 2:
            return []

        changes = []
        for i in range(1, len(messages)):
            # Get embeddings for consecutive messages
            prev_embedding = self.db.embed_text(messages[i-1].content)
            curr_embedding = self.db.embed_text(messages[i].content)

            if prev_embedding is None or curr_embedding is None:
                # Fallback to keyword-based similarity
                similarity = self._keyword_similarity(messages[i-1].content, messages[i].content)
            else:
                # Calculate cosine similarity
                similarity = self._cosine_similarity(prev_embedding, curr_embedding)

            if similarity < SEMANTIC_SIMILARITY_THRESHOLD:
                changes.append(i)

        return changes

    def detect_task_completion(self, executions: List[AgentExecution]) -> List[int]:
        """Detect task completion markers"""
        completions = []
        for i, exec in enumerate(executions):
            if exec.status == "completed" and exec.result_summary:
                completions.append(i)

        return completions

    def _cosine_similarity(self, vec1, vec2) -> float:
        """Calculate cosine similarity between two vectors"""
        try:
            # Try numpy first (if available)
            import numpy as np
            v1 = np.array(vec1) if not isinstance(vec1, np.ndarray) else vec1
            v2 = np.array(vec2) if not isinstance(vec2, np.ndarray) else vec2

            # Check for zero-magnitude vectors before dividing (prevents NaN)
            norm1 = np.linalg.norm(v1)
            norm2 = np.linalg.norm(v2)
            if norm1 == 0 or norm2 == 0:
                return 0.0

            return float(np.dot(v1, v2) / (norm1 * norm2))
        except (ImportError, ValueError, TypeError) as e:
            # Fallback to pure Python implementation
            logger.debug(f"Numpy calculation failed, using pure Python: {e}")
            import math
            try:
                # Calculate dot product
                dot_product = sum(a * b for a, b in zip(vec1, vec2))

                # Calculate magnitudes
                magnitude1 = math.sqrt(sum(a * a for a in vec1))
                magnitude2 = math.sqrt(sum(b * b for b in vec2))

                # Avoid division by zero
                if magnitude1 == 0 or magnitude2 == 0:
                    return 0.0

                return dot_product / (magnitude1 * magnitude2)
            except (ValueError, TypeError, ZeroDivisionError) as e:
                logger.warning(f"Cosine similarity calculation failed: {e}")
                return 0.0

    def _keyword_similarity(self, text1: str, text2: str) -> float:
        """
        Calculate keyword-based similarity as fallback when embeddings fail.

        Uses weighted word overlap with stemming for better semantic detection.
        Returns value between 0.0 (no similarity) and 1.0 (identical).
        """
        try:
            # Tokenize and normalize to lowercase
            words1 = text1.lower().split()
            words2 = text2.lower().split()

            # Handle edge cases
            if not words1 or not words2:
                return 0.0

            # Calculate weighted overlap (prefer common words)
            set1 = set(words1)
            set2 = set(words2)

            # Intersection (words in both)
            intersection = set1.intersection(set2)

            # Union (words in either)
            union = set1.union(set2)

            if not union:
                return 0.0

            # Calculate Dice coefficient (2 * |intersection| / (|set1| + |set2|))
            # This gives more weight to overlap than Jaccard
            dice = 2 * len(intersection) / (len(set1) + len(set2))

            return dice

        except Exception as e:
            logger.warning(f"Keyword similarity calculation failed: {e}")
            return 0.0


class _ByokLLMAdapter:
    """Adapter exposing a BYOK handler's generate_response() behind the
    LLMService.generate() interface that CanvasSummaryService calls.

    # BUG FIX: __init__ documents that injecting ``byok_handler`` lets mocks
    # of ``byok_handler.generate_response`` drive summary generation, but the
    # raw handler was handed to CanvasSummaryService, which calls
    # ``.generate(...)`` — a method BYOKHandler does not have. Every
    # byok-injected summary therefore errored and silently fell back to
    # metadata extraction.
    """

    def __init__(self, handler: Any):
        self._handler = handler

    async def generate(self, prompt: str, **kwargs: Any) -> str:
        return await self._handler.generate_response(prompt=prompt, **kwargs)


class EpisodeSegmentationService:
    """Creates episodes from agent sessions and executions"""

    def __init__(
        self,
        db: Session,
        byok_handler: Optional[Any] = None,
        llm_service: Optional[LLMService] = None,
        lancedb: Optional[Any] = None,
    ):
        """
        Initialize the episode segmentation service.

        Args:
            db: SQLAlchemy session.
            byok_handler: Optional BYOK handler (legacy / test injection).
                Accepted for backwards compatibility with tests that inject
                a Mock LLM provider. Stored on ``self.byok_handler``; when
                provided AND ``llm_service`` is not, the handler is also
                used as the LLM service so tests that mock
                ``byok_handler.generate_response`` can still drive summary
                generation. When ``None``, a default ``LLMService`` is
                constructed (see ``_init_default_llm_service``).
            llm_service: Optional LLMService instance. Takes precedence over
                ``byok_handler`` when both are supplied.
            lancedb: Optional LanceDB handler injection point (test-only).
                When ``None``, the global handler is fetched via
                ``get_lancedb_handler()``.
        """
        self.db = db
        self.lancedb = lancedb if lancedb is not None else get_lancedb_handler()
        self.detector = EpisodeBoundaryDetector(self.lancedb)

        # Resolve LLM service with the following precedence:
        #   1. Explicit ``llm_service`` kwarg
        #   2. ``byok_handler`` (legacy / test injection) — when supplied we
        #      treat it as the LLM service so existing tests that mock
        #      ``byok_handler.generate_response`` continue to drive summary
        #      generation.
        #   3. Default ``LLMService(workspace_id="default")``
        if llm_service is not None:
            resolved_llm = llm_service
        elif byok_handler is not None:
            # BUG FIX: wrap the handler in _ByokLLMAdapter so its
            # generate_response() is reachable through the generate() call
            # CanvasSummaryService makes (see adapter docstring).
            resolved_llm = _ByokLLMAdapter(byok_handler)
        else:
            resolved_llm = self._init_default_llm_service()

        self.llm_service = resolved_llm
        # Always expose ``byok_handler`` for backwards-compatible attribute
        # access (tests assert ``service.byok_handler is not None``). When
        # the caller did not inject one, fall back to the resolved LLM
        # service so the attribute is never ``None``.
        self.byok_handler = byok_handler if byok_handler is not None else resolved_llm

        # Initialize CanvasSummaryService
        self.canvas_summary_service = CanvasSummaryService(
            llm_service=self.llm_service
        )

    @staticmethod
    def _init_default_llm_service() -> LLMService:
        """Construct the default ``LLMService`` used when no handler is injected."""
        return LLMService(workspace_id="default")

    @staticmethod
    def _deterministic_episode_id(
        session_id: str, agent_id: str, execution_id: str
    ) -> str:
        """Stable uuid for the exact (agent, session, execution) run.

        Uses uuid5 so sequential retries of the same run compute the same
        primary key on every process/restart. The input includes all three
        identity dimensions: the same execution in a different session (or by
        a different agent) is deliberately a different episode.
        """
        return str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"agent-chat-episode:{agent_id}:{session_id}:{execution_id}",
            )
        )

    def _resolve_bound_execution(
        self,
        execution_id: str,
        session: ChatSession,
        agent_id: str,
    ) -> Optional[AgentExecution]:
        """Return the exact execution only when its persisted receipt matches.

        An exact caller supplies one server-trusted execution id. That id is
        accepted only when the execution itself persists
        ``metadata_json["session_id"] == str(session.id)`` and its
        ``agent_id`` exactly equals the requested agent. There is no reverse
        link or same-agent/time-window inference here: missing or
        contradictory linkage returns ``None`` so the caller can refuse the
        exact path instead of silently relabeling a legacy episode.

        Owner and tenant checks remain as additional contradictions when the
        records expose them; the session/agent receipt is mandatory.
        """
        try:
            execution = self.db.query(AgentExecution).filter(
                AgentExecution.id == execution_id
            ).first()
        except Exception as e:
            logger.warning(f"Failed to load execution {execution_id}: {e}")
            return None

        if execution is None:
            logger.warning(f"Execution {execution_id} not found")
            return None

        # --- mandatory exact session receipt -------------------------------
        target_session_id = getattr(session, "id", None)
        persisted_session_id = _persisted_session_identity(execution)
        if target_session_id is None or persisted_session_id is None:
            logger.warning(
                f"Execution {execution_id} has no persisted session_id "
                f"receipt for session {target_session_id}"
            )
            return None
        if persisted_session_id != str(target_session_id):
            logger.warning(
                f"Execution {execution_id} persists session "
                f"{persisted_session_id}, not {target_session_id}"
            )
            return None

        # --- mandatory exact agent identity --------------------------------
        exec_agent_id = getattr(execution, "agent_id", None)
        if exec_agent_id is None or str(exec_agent_id) != str(agent_id):
            logger.warning(
                f"Execution {execution_id} belongs to agent {exec_agent_id}, "
                f"not {agent_id}"
            )
            return None

        metadata = getattr(execution, "metadata_json", None) or {}
        if not isinstance(metadata, dict):
            metadata = {}

        # --- owner binding --------------------------------------------------
        agent_row = (
            self.db.query(AgentRegistry)
            .filter(AgentRegistry.id == agent_id)
            .first()
        )
        owner_refs = set()
        for key in ("user_id", "owner_id", "owner_user_id"):
            value = metadata.get(key)
            if value:
                owner_refs.add(value)
        if agent_row is not None and getattr(agent_row, "user_id", None):
            owner_refs.add(agent_row.user_id)
        session_user_id = getattr(session, "user_id", None)
        if session_user_id and owner_refs and session_user_id not in owner_refs:
            logger.warning(
                f"Execution {execution_id} owner(s) {sorted(owner_refs)} do not "
                f"match session owner {session_user_id}"
            )
            return None

        # --- tenant binding (when both sides know it) ----------------------
        exec_tenant_id = getattr(execution, "tenant_id", None)
        service_tenant_id = getattr(self, "tenant_id", None)
        if service_tenant_id and exec_tenant_id and service_tenant_id != exec_tenant_id:
            logger.warning(
                f"Execution {execution_id} tenant {exec_tenant_id} does not "
                f"match service tenant {service_tenant_id}"
            )
            return None
        agent_tenant_id = (
            getattr(agent_row, "tenant_id", None) if agent_row is not None else None
        )
        if agent_tenant_id and exec_tenant_id and agent_tenant_id != exec_tenant_id:
            logger.warning(
                f"Execution {execution_id} tenant {exec_tenant_id} does not "
                f"match agent tenant {agent_tenant_id}"
            )
            return None

        return execution

    @staticmethod
    def _existing_episode_payload(
        row: AgentEpisode,
        session: ChatSession,
        execution_id: str,
    ) -> Dict[str, Any]:
        """Reconstruct the episode dict a retry would otherwise rebuild.

        Read-only: used when the deterministic ledger row already exists so
        no columns, segments, back-links, or vector documents are rewritten.
        """
        metadata = getattr(row, "metadata_json", None) or {}
        if not isinstance(metadata, dict):
            metadata = {}
        return {
            "id": row.id,
            "title": metadata.get("title") or row.task_description or "Episode",
            "description": metadata.get("description") or "",
            "summary": metadata.get("summary") or row.task_description or "",
            "agent_id": row.agent_id,
            "user_id": getattr(session, "user_id", None),
            "workspace_id": getattr(row, "workspace_id", None) or "default",
            "tenant_id": getattr(row, "tenant_id", None),
            "session_id": getattr(row, "session_id", None)
            or getattr(session, "id", None),
            "execution_id": getattr(row, "execution_id", None) or execution_id,
            "status": getattr(row, "status", None),
            "outcome": getattr(row, "outcome", None),
            "topics": metadata.get("topics", []),
            "maturity_at_time": getattr(row, "maturity_at_time", None),
            "human_intervention_count": getattr(
                row, "human_intervention_count", 0
            )
            or 0,
            "constitutional_score": getattr(row, "constitutional_score", None),
            "canvas_ids": (
                metadata.get("canvas_ids")
                or getattr(row, "canvas_ids", None)
                or []
            ),
            "canvas_action_count": (
                metadata.get("canvas_action_count")
                or getattr(row, "canvas_action_count", 0)
                or 0
            ),
            "feedback_ids": metadata.get("feedback_ids", []),
            "reused": True,
        }

    def _resolve_execution_canvas_audits(
        self, execution: Optional[AgentExecution]
    ) -> List[CanvasAudit]:
        """Return the durable verified presentation rows for one execution.

        Session-scoped ``CanvasAudit`` rows are chat context, not execution
        provenance. Only receipts retained on this exact ``AgentExecution``
        that still resolve to the same Canvas/audit agent and tenant/workspace
        scope are returned. Missing, stale, or contradictory receipts prove
        nothing and are therefore absent (never replaced by a session row).
        """
        if execution is None:
            return []
        metadata = getattr(execution, "metadata_json", None)
        if not isinstance(metadata, dict):
            metadata = {}
        receipts = metadata.get("canvas_presentation_receipts")
        if not receipts:
            return []
        try:
            from tools.canvas_tool import resolve_retained_presentation_receipts

            return resolve_retained_presentation_receipts(
                self.db,
                receipts,
                execution_id=getattr(execution, "id", None),
                agent_id=getattr(execution, "agent_id", None),
                tenant_id=getattr(execution, "tenant_id", None),
                workspace_id=getattr(execution, "workspace_id", None),
            )
        except Exception as exc:  # noqa: BLE001 - unavailable proof is absent
            logger.debug(
                "execution canvas receipts skipped: %s", type(exc).__name__)
            return []

    async def create_episode_from_session(
        self,
        session_id: str,
        agent_id: str,
        title: Optional[str] = None,
        force_create: bool = False,
        execution_id: Optional[str] = None,
    ) -> Optional[Any]:
        """
        Main method: Create episode from chat session

        Args:
            session_id: ChatSession ID
            agent_id: Agent ID
            title: Optional title (auto-generated if not provided)
            force_create: Force episode creation even if small
            execution_id: Optional exact AgentExecution id supplied by the
                server for the run that produced this session turn. When
                provided, the execution must persist
                ``metadata_json["session_id"] == session_id`` and an exact
                matching ``agent_id``; missing or contradictory linkage
                returns ``None`` rather than falling back to a legacy episode.
                The exact run is the only execution bound to the episode. Its
                real workspace/tenant are used for the ledger row and the
                mapped AgentEpisode ``session_id``/``execution_id`` columns
                are populated. A deterministic episode id makes sequential or
                concurrent retries of the exact run + session reuse the
                existing row instead of writing duplicate children. Positional
                callers are unaffected because the argument is appended last;
                omitting it preserves the legacy UUID / default-workspace
                behavior exactly.

        Returns:
            Created Episode object or None
        """
        # 1. Fetch session data
        session = self.db.query(ChatSession).filter(
            ChatSession.id == session_id
        ).first()

        if not session:
            logger.error(f"Session {session_id} not found")
            return None

        # 1.5 Resolve the optional exact execution identity. When an
        # execution id is supplied it is a hard identity contract: the
        # execution must persist this exact chat session and agent. Missing
        # or contradictory linkage returns None rather than silently falling
        # back to a legacy episode that could relabel a different run.
        bound_execution = None
        episode_id: Optional[str] = None
        exact_execution = bool(execution_id)
        if exact_execution:
            bound_execution = self._resolve_bound_execution(
                execution_id=execution_id,
                session=session,
                agent_id=agent_id,
            )
            if bound_execution is None:
                logger.warning(
                    f"Execution {execution_id} lacks exact persisted linkage "
                    f"to session {session_id}/agent {agent_id}; refusing to "
                    f"create an episode"
                )
                return None

            # Deterministic id: retrying the exact (agent, session,
            # execution) triple lands on the same primary key, so the
            # ledger keeps exactly one episode for the run.
            episode_id = self._deterministic_episode_id(
                session_id=session_id,
                agent_id=agent_id,
                execution_id=execution_id,
            )
            existing = self.db.query(AgentEpisode).filter(
                AgentEpisode.id == episode_id
            ).first()
            if existing is not None:
                # Sequential retry: the run already owns a ledger row.
                # Do not rewrite it (in particular never rewrite a
                # completed row) and do not create duplicate segments,
                # feedback back-links, or LanceDB documents.
                logger.info(
                    f"Episode {episode_id} already exists for execution "
                    f"{execution_id} (status={existing.status}); reusing"
                )
                return self._existing_episode_payload(
                    existing, session=session, execution_id=execution_id
                )

        # 2. Get messages and executions
        messages = self.db.query(ChatMessage).filter(
            ChatMessage.conversation_id == session_id
        ).order_by(ChatMessage.created_at.asc()).all()

        # An exact caller binds exactly one requested run. Inferred legacy
        # rows (same agent/session time window) must not add execution
        # segments to that run. Legacy callers keep the existing
        # session-affinity query below unchanged.
        if exact_execution:
            executions = [bound_execution]
        else:
            # Executions carry an exact persisted chat identity (the same
            # ``metadata_json.session_id`` convention used by the canonical
            # chat execution writer). Bind on that identity first; apply the
            # legacy same-agent time window only to rows that predate session
            # affinity. A run bound to a different chat is never borrowed.
            from sqlalchemy import and_, or_

            last_message_time = None
            if messages:
                candidate_last_time = getattr(messages[-1], "created_at", None)
                if isinstance(candidate_last_time, datetime):
                    last_message_time = candidate_last_time
            session_key = AgentExecution.metadata_json["session_id"].as_string()
            legacy_window = [
                AgentExecution.started_at >= session.created_at,
            ]
            if last_message_time is not None:
                legacy_window.append(
                    AgentExecution.started_at <= last_message_time)
            executions_query = self.db.query(AgentExecution).filter(
                AgentExecution.agent_id == agent_id,
                or_(
                    session_key == str(session_id),
                    and_(
                        or_(session_key.is_(None), session_key == ""),
                        *legacy_window,
                    ),
                ),
            )
            executions = _select_session_executions(
                executions_query.order_by(AgentExecution.started_at.asc()).all(),
                session_id,
                last_message_time,
            )

        # 2.5. Fetch canvas and feedback context (NEW)
        # An exact run derives its episode canvas provenance only from the
        # verified presentation receipts retained on that AgentExecution.
        # Session-scoped audits (including unrelated manual edits in the same
        # chat) stay chat context and must not become this episode's metadata
        # or receive its back-link. Legacy callers without an exact run keep
        # the existing session-scoped behavior unchanged.
        if exact_execution:
            canvas_audits = self._resolve_execution_canvas_audits(
                bound_execution
            )
        else:
            canvas_audits = self._fetch_canvas_context(session_id)
        feedback_records = self._fetch_feedback_context(session_id, agent_id, [e.id for e in executions])

        # 2.6. Extract canvas context with LLM-generated summaries (Phase 21)
        # Extract agent task from first message for context
        agent_task = None
        if messages and len(messages) > 0:
            agent_task = messages[0].content if messages[0].role == "user" else None

        # Derive outcome early so the canvas summary record carries it
        # (Gap B). Previously the canvas summary and the episode outcome
        # were computed in parallel and never joined — summary was
        # outcome-agnostic, which made "show me successful episodes where
        # the canvas showed X" unanswerable.
        episode_outcome = self._derive_outcome(executions)
        # Chat-only sessions have no execution records; a completed exchange
        # with a substantive assistant reply is a successful episode. Leaving
        # these "unknown" meant graduation episode-counts could never advance
        # for chat-trained agents.
        if episode_outcome == "unknown" and any(
            getattr(m, "role", "") == "assistant" and getattr(m, "content", None)
            for m in messages
        ):
            episode_outcome = "success"

        # Generate LLM summary for most recent canvas
        if canvas_audits:
            canvas_context = await self._extract_canvas_context_llm(
                canvas_audit=canvas_audits[0],
                agent_task=agent_task,
                outcome=episode_outcome,
            )
        else:
            canvas_context = {}

        if not messages and not executions:
            logger.warning(f"No data for session {session_id}")
            return None

        # Check minimum size (unless forced)
        total_items = len(messages) + len(executions)
        if total_items < 2 and not force_create:
            logger.info(f"Session {session_id} too small for episode ({total_items} items)")
            return None

        # 3. Detect boundaries
        message_boundaries = set()
        message_boundaries.update(self.detector.detect_time_gap(messages))
        message_boundaries.update(self.detector.detect_topic_changes(messages))

        # 4. Build the episode record. Production keeps this as a dict (the
        # ORM model is AgentEpisode but this service does not persist it
        # directly — segments + LanceDB archival are the source of truth).
        # We surface canvas_ids / feedback_ids / canvas_action_count on the
        # dict so callers (and tests) can verify source-record linkage.
        if episode_id is None:
            # Legacy path (no exact execution supplied): random identity.
            episode_id = str(uuid.uuid4())

        # Real identity of the persisted run when an execution was supplied;
        # legacy default otherwise. AgentEpisode.tenant_id is NOT NULL, so
        # fall back to the service/env tenant or "default".
        workspace_id = (
            getattr(bound_execution, "workspace_id", None)
            if bound_execution is not None
            else None
        ) or "default"
        tenant_id = (
            getattr(bound_execution, "tenant_id", None)
            if bound_execution is not None
            else None
        ) or getattr(self, "tenant_id", None) or "default"

        episode = {
            "id": episode_id,
            "title": title or self._generate_title(messages, executions),
            "description": self._generate_description(messages, executions),
            "summary": self._generate_summary(messages, executions),
            "agent_id": agent_id,
            "user_id": session.user_id,
            "workspace_id": workspace_id,
            "tenant_id": tenant_id,
            "session_id": session_id,
            "execution_id": execution_id if bound_execution is not None else None,
            "status": "completed",
            "outcome": episode_outcome,  # derived once at line 274
            "topics": self._extract_topics(messages, executions),
            "maturity_at_time": (
                self._get_agent_maturity(agent_id)
                if agent_id is not None else "STUDENT"
            ),
            "human_intervention_count": self._count_interventions(executions),
            "constitutional_score": None,
            # Source-record linkage (populated by the back-linkage step
            # below; declared up-front so the schema is stable).
            "canvas_ids": [c.id for c in canvas_audits],
            "canvas_action_count": len(canvas_audits),
            "feedback_ids": [f.id for f in feedback_records],
        }

        # Legacy compatibility: a session can carry no agent identity.
        # AgentEpisode.agent_id is NOT NULL, so writing the ledger parent would
        # raise an IntegrityError and there is no valid parent for segments or
        # feedback/canvas back-links to reference. Return the same advisory
        # episode dict without a fake ledger entry, dangling children, or a
        # mutated source record. The exact-execution path already requires a
        # matching agent above, so it remains strict.
        if agent_id is None:
            logger.warning(
                f"Session {session_id} has no agent_id; returning advisory "
                f"episode without persisting AgentEpisode or segments"
            )
            return episode

        # 4.5. Persist the AgentEpisode ledger parent FIRST and flush it in
        # this transaction. EpisodeSegment.episode_id and the CanvasAudit /
        # AgentFeedback back-links all reference this row; with foreign keys
        # enforced, committing children before the parent fails. The flush is
        # not a commit: the parent, every child segment, and every back-link
        # still land together on the single SQL commit below.
        try:
            # The agent's REAL confidence — a hardcoded 0.5 here fed the
            # readiness confidence factor (0.2 weight at INTERN) a constant
            # unrelated to how the hire is actually doing.
            _agent_row = (
                self.db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).first()
            )
            _real_confidence = (
                float(_agent_row.confidence_score)
                if _agent_row is not None and _agent_row.confidence_score is not None
                else 0.5
            )
            _ledger_metadata = {
                "session_id": session_id,
                "topics": episode.get("topics", []),
            }
            if bound_execution is not None:
                # Keep enough identity on the row to reconstruct it on a
                # retry without rewriting the completed episode.
                _ledger_metadata.update({
                    "execution_id": execution_id,
                    "workspace_id": workspace_id,
                    "tenant_id": tenant_id,
                    "title": episode.get("title"),
                    "description": episode.get("description"),
                    "summary": episode.get("summary"),
                    "canvas_ids": episode.get("canvas_ids", []),
                    "canvas_action_count": episode.get("canvas_action_count", 0),
                    "feedback_ids": episode.get("feedback_ids", []),
                })
            self.db.add(AgentEpisode(
                id=episode_id,
                agent_id=agent_id,
                tenant_id=tenant_id,
                execution_id=execution_id if bound_execution is not None else None,
                workspace_id=workspace_id,
                session_id=session_id if bound_execution is not None else None,
                canvas_ids=episode.get("canvas_ids", []),
                canvas_action_count=episode.get("canvas_action_count", 0),
                task_description=episode.get("task_description") or episode.get("summary"),
                maturity_at_time=episode.get("maturity_at_time") or "student",
                constitutional_score=episode.get("constitutional_score"),
                human_intervention_count=episode.get("human_intervention_count") or 0,
                confidence_score=_real_confidence,
                outcome="success" if episode_outcome in ("success", "completed") else (episode_outcome or "partial"),
                success=episode_outcome in ("success", "completed"),
                status="completed",
                metadata_json=_ledger_metadata,
            ))
            self.db.flush()
        except IntegrityError:
            # A concurrent exact retry may have inserted the same
            # deterministic parent primary key first. Roll back this entire
            # attempt and reuse the winner's committed row. If no such row
            # exists this is a genuine integrity failure, not a retry race,
            # so it must not be swallowed or mislabeled as a reused episode.
            self.db.rollback()
            if exact_execution:
                existing = self.db.query(AgentEpisode).filter(
                    AgentEpisode.id == episode_id
                ).first()
                if existing is not None:
                    logger.info(
                        f"Concurrent retry lost insert race for episode "
                        f"{episode_id}; reusing committed row"
                    )
                    return self._existing_episode_payload(
                        existing, session=session, execution_id=execution_id
                    )
            raise
        except Exception:
            self.db.rollback()
            raise

        # 4.6. Link source records to the now-flushed parent row.
        for canvas in canvas_audits:
            canvas.episode_id = episode_id

        for feedback in feedback_records:
            feedback.episode_id = episode_id

        # 5. Create child segments without committing. The single commit
        # below makes the ledger parent, all SQL segments, and all audit
        # back-links durable together (or rolls them all back together).
        try:
            await self._create_segments(
                episode,
                messages,
                executions,
                message_boundaries,
                canvas_context,
                commit=False,
            )
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            if exact_execution:
                existing = self.db.query(AgentEpisode).filter(
                    AgentEpisode.id == episode_id
                ).first()
                if existing is not None:
                    logger.info(
                        f"Concurrent retry conflict for episode {episode_id}; "
                        f"reusing committed row"
                    )
                    return self._existing_episode_payload(
                        existing, session=session, execution_id=execution_id
                    )
            raise
        except Exception:
            self.db.rollback()
            raise

        # 6. Archive to LanceDB only after the SQL transaction is durable.
        # LanceDB is a separate store: this is best-effort and is NOT atomic
        # with the ledger/segments/back-links committed above.
        try:
            await self._archive_to_lancedb(episode, canvas_context)
        except Exception as archive_err:
            logger.error(
                f"Failed to archive episode {episode_id} to LanceDB after "
                f"SQL commit (separate store): {archive_err}"
            )

        logger.info(f"Created episode {episode['id']} from session {session_id}")
        return episode

    def _generate_title(self, messages, executions) -> str:
        """Generate episode title using LLM or heuristics"""
        # Simple heuristic for now
        if messages:
            first_user_msg = next((m for m in messages if m.role == "user"), None)
            if first_user_msg:
                # Truncate to 50 chars
                content = first_user_msg.content
                if len(content) > 50:
                    return content[:47] + "..."
                return content

        return f"Episode from {datetime.now().strftime('%Y-%m-%d %H:%M')}"

    def _generate_description(self, messages, executions) -> str:
        """Generate episode description"""
        msg_count = len(messages)
        exec_count = len(executions)
        return f"Episode with {msg_count} messages and {exec_count} executions"

    def _generate_summary(self, messages, executions) -> str:
        """Generate episode summary"""
        # For now, just concatenate first and last messages
        if messages:
            first_content = messages[0].content[:100]
            last_content = messages[-1].content[:100]
            return f"Started: {first_content}...\nEnded: {last_content}"
        return "Episode summary"

    def _calculate_duration(self, messages, executions) -> Optional[int]:
        """Calculate episode duration in seconds"""
        all_timestamps = []

        for m in messages:
            if m.created_at:
                all_timestamps.append(m.created_at)

        for e in executions:
            # AgentExecution has started_at/completed_at (no created_at field).
            if e.started_at:
                all_timestamps.append(e.started_at)
            if e.completed_at:
                all_timestamps.append(e.completed_at)

        if len(all_timestamps) < 2:
            return None

        all_timestamps.sort()
        duration = (all_timestamps[-1] - all_timestamps[0]).total_seconds()
        return int(duration)

    def _extract_topics(self, messages, executions) -> List[str]:
        """Extract topics from episode content"""
        # Simple keyword extraction for now
        topics = set()

        for m in messages:
            # Handle missing or None content gracefully
            if not m or not hasattr(m, 'content') or not m.content:
                continue

            # Extract common words as topics (very basic)
            words = m.content.lower().split()
            topics.update([w for w in words if len(w) > 4][:3])

        # Also extract from execution descriptions so execution-only episodes
        # still surface meaningful topics (mirrors _extract_entities handling).
        for e in executions:
            task_desc = getattr(e, 'task_description', None) or \
                       getattr(e, 'input_summary', None) or \
                       getattr(e, 'result_summary', None)
            if not task_desc:
                continue
            words = str(task_desc).lower().split()
            topics.update([w for w in words if len(w) > 4][:3])

        return list(topics)[:5]

    def _extract_entities(self, messages, executions) -> List[str]:
        """Extract named entities from episode using regex-based NLP"""
        import re
        entities = set()

        # Extract from messages
        for msg in messages:
            # Handle missing or None content gracefully
            if not msg or not hasattr(msg, 'content') or not msg.content:
                continue

            content = msg.content

            # Email addresses
            emails = re.findall(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', content)
            entities.update(emails)

            # Phone numbers (US format)
            phones = re.findall(r'\b\d{3}[-.]?\d{3}[-.]?\d{4}\b', content)
            entities.update(phones)

            # URLs
            urls = re.findall(r'https?://[^\s<>"{}|\\^`\[\]]+', content)
            entities.update(urls)

            # Extract from metadata if available (ChatMessage may not have this field)
            metadata = getattr(msg, 'metadata_json', None)
            if metadata and isinstance(metadata, dict):
                for key, value in metadata.items():
                    if isinstance(value, str) and 3 < len(value) < 50:
                        # Filter for likely entities (alphanumeric with some special chars)
                        if re.match(r'^[A-Za-z0-9._@-]+$', value):
                            entities.add(value)

        # Extract from executions
        for exec in executions:
            # Try multiple field names for task description
            task_desc = getattr(exec, 'task_description', None) or \
                       getattr(exec, 'input_summary', None) or \
                       getattr(exec, 'result_summary', None)

            if task_desc:
                # Extract task-related entities
                words = task_desc.split()
                # Capitalized words might be proper nouns
                for word in words:
                    if word[0].isupper() and len(word) > 3:
                        entities.add(word)

            # Extract from execution metadata if available
            metadata = getattr(exec, 'metadata_json', None)
            if metadata and isinstance(metadata, dict):
                for key, value in metadata.items():
                    if isinstance(value, str) and 3 < len(value) < 50:
                        entities.add(value)

        # Return limited list to avoid overwhelming
        return list(entities)[:20]

    def _calculate_importance(self, messages, executions) -> float:
        """Calculate episode importance score (0.0 to 1.0)"""
        # Simple heuristic based on activity
        score = 0.5  # Base score

        # More messages = higher importance
        if len(messages) > 10:
            score += 0.2
        elif len(messages) > 5:
            score += 0.1

        # Executions increase importance
        if len(executions) > 0:
            score += 0.1

        return min(1.0, score)

    def _get_agent_maturity(self, agent_id: str) -> str:
        """Get current agent maturity level"""
        agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id
        ).first()

        if agent:
            if hasattr(agent.status, 'value'):
                return agent.status.value
            return str(agent.status)

        return "STUDENT"

    def _count_interventions(self, executions: List[AgentExecution]) -> int:
        """Count human interventions during episode"""
        count = 0
        for exec in executions:
            # Check if execution had human intervention
            if exec.metadata_json and exec.metadata_json.get("human_intervention"):
                count += 1
        return count

    def _derive_outcome(self, executions: List[AgentExecution]) -> str:
        """
        Derive episode outcome from constituent execution statuses.

        Returns one of: 'success' | 'failure' | 'partial' | 'unknown'.
        - failure: any execution failed
        - success: all executions completed successfully
        - partial: mix without explicit failure (e.g. max_steps_exceeded)
        - unknown: no executions to derive from

        This is stored in LanceDB metadata so retrieval can prefilter on it
        BEFORE vector search — cosine similarity cannot reliably separate
        near-identical success/failure snapshots (general critique, fixed).
        """
        if not executions:
            return "unknown"
        statuses = []
        for exec in executions:
            s = getattr(exec, "status", None)
            statuses.append(str(s).lower() if s else "")
        if any("fail" in s or "error" in s for s in statuses):
            return "failure"
        if all("complete" in s or "success" in s for s in statuses) and statuses:
            # Tool errors recorded at the integration chokepoint make the
            # turn partial, not a clean success — the evolution harness
            # learns from failures, and swallowed tool errors used to be
            # invisible here.
            for exec in executions:
                if (getattr(exec, "metadata_json", None) or {}).get("tool_errors"):
                    return "partial"
            return "success"
        return "partial"

    def _extract_human_edits(self, executions: List[AgentExecution]) -> List[Dict[str, Any]]:
        """Extract human corrections during episode"""
        edits = []
        for exec in executions:
            if exec.metadata_json and exec.metadata_json.get("human_corrections"):
                edits.extend(exec.metadata_json["human_corrections"])
        return edits

    def _get_world_model_version(self) -> str:
        """Get current world model version from environment or configuration"""
        # Check environment variable first
        version = os.getenv("WORLD_MODEL_VERSION")
        if version:
            return version

        # Check database for version configuration
        try:
            from core.models import SystemConfig
            config = self.db.query(SystemConfig).filter(
                SystemConfig.key == "world_model_version"
            ).first()

            if config and config.value:
                return config.value
        except Exception as e:
            logger.debug(f"Could not fetch world model version from DB: {e}")

        # Return default version
        return "v1.0"

    def _execution_canvas_context(self, execution: AgentExecution) -> Optional[Dict[str, Any]]:
        """Return exact receipt-backed canvas context for one execution.

        Session-scoped CanvasAudit rows are chat context, not execution
        provenance. An execution segment may carry canvas context only when the
        AgentExecution itself persisted verified presentation receipts and each
        receipt still resolves to the exact CanvasAudit row for the same agent
        and scope.
        """
        try:
            metadata = (
                execution.metadata_json
                if isinstance(execution.metadata_json, dict) else {})
            receipts = metadata.get("canvas_presentation_receipts")
            from tools.canvas_tool import resolve_retained_presentation_receipts

            validated = resolve_retained_presentation_receipts(
                self.db,
                receipts,
                execution_id=execution.id,
                agent_id=execution.agent_id,
                tenant_id=execution.tenant_id,
                workspace_id=execution.workspace_id,
            )
            if not validated:
                # Older executions may carry only an explicit canvas id. It
                # is advisory context for the transcript, never an action id
                # or proof that this run presented anything.
                legacy_canvas_id = str(metadata.get("canvas_id") or "").strip()
                if not legacy_canvas_id:
                    return None
                return {
                    "canvas_id": legacy_canvas_id,
                    "canvas_ids": [legacy_canvas_id],
                    "presentation_summary": (
                        "Legacy explicit canvas reference (advisory only; "
                        "no verified presentation action)"),
                    "context_basis": "legacy_explicit_metadata_advisory",
                }
            canvas_ids = []
            for audit in validated:
                canvas_id = str(audit.canvas_id or "")
                if canvas_id and canvas_id not in canvas_ids:
                    canvas_ids.append(canvas_id)
            return {
                "canvas_id": canvas_ids[-1] if canvas_ids else None,
                "canvas_ids": canvas_ids,
                "canvas_action_ids": [audit.id for audit in validated],
                "canvas_action_count": len(validated),
                "presentation_summary": (
                    f"Verified canvas presentations: {len(validated)} "
                    f"across {len(canvas_ids)} canvas"
                    f"{'es' if len(canvas_ids) != 1 else ''}"),
                "context_basis": "verified_presentation_receipt",
            }
        except Exception as exc:  # noqa: BLE001 - unavailable proof is absent
            logger.debug(
                "execution canvas context skipped: %s", type(exc).__name__)
            return None

    async def _create_segments(
        self,
        episode: dict,
        messages: List[ChatMessage],
        executions: List[AgentExecution],
        boundaries: set,
        canvas_context: Optional[Dict[str, Any]] = None,
        commit: bool = True,
    ):
        """Create episode segments from messages and executions.

        ``commit`` defaults to True so direct/legacy callers retain the old
        contract. ``create_episode_from_session`` passes False and commits the
        already-flushed ledger parent, back-links, and segments exactly once.
        """
        segment_order = 0

        # Session-scoped Canvas context is legitimate for the chat transcript
        # only. Mark it explicitly so an execution segment can never inherit it
        # as execution attribution (execution canvases come from exact verified
        # presentation receipts on the AgentExecution).
        chat_canvas_context = (
            {**canvas_context, "context_basis": "chat_session"}
            if isinstance(canvas_context, dict) else canvas_context)

        # Create conversation segments from messages
        if messages:
            current_segment_messages = []

            for i, msg in enumerate(messages):
                current_segment_messages.append(msg)

                # Create segment at boundaries
                if i in boundaries or i == len(messages) - 1:
                    if current_segment_messages:
                        segment = EpisodeSegment(
                            id=str(uuid.uuid4()),
                            episode_id=episode["id"],
                            segment_type="conversation",
                            sequence_order=segment_order,
                            content=self._format_messages(current_segment_messages),
                            content_summary=self._summarize_messages(current_segment_messages),
                            source_type="chat_message",
                            source_id=current_segment_messages[0].id,
                            canvas_context=chat_canvas_context  # chat-only context
                        )
                        self.db.add(segment)
                        segment_order += 1
                        current_segment_messages = []

        # Create execution segments
        for exec in executions:
            segment = EpisodeSegment(
                id=str(uuid.uuid4()),
                episode_id=episode["id"],
                segment_type="execution",
                sequence_order=segment_order,
                content=self._format_execution(exec),
                content_summary=exec.result_summary or "Agent execution",
                source_type="agent_execution",
                source_id=exec.id,
                # Exact receipt-backed attribution for THIS execution. Never
                # the enclosing chat session's CanvasAudit rows.
                canvas_context=self._execution_canvas_context(exec),
            )
            self.db.add(segment)
            segment_order += 1

        if commit:
            self.db.commit()

    def _format_messages(self, messages: List[ChatMessage]) -> str:
        """Format messages as text"""
        return "\n".join([
            f"{m.role}: {m.content}"
            for m in messages
        ])

    def _summarize_messages(self, messages: List[ChatMessage]) -> str:
        """Summarize messages"""
        if not messages:
            return ""

        first_msg = messages[0].content[:50]
        if len(messages) == 1:
            return first_msg
        return f"{first_msg}... ({len(messages)} messages)"

    def _format_execution(self, exec: AgentExecution) -> str:
        """Format execution as text"""
        task_desc = getattr(exec, 'task_description', None) or \
                   getattr(exec, 'input_summary', None) or 'Unknown'

        parts = [
            f"Task: {task_desc}",
            f"Status: {exec.status}"
        ]

        if exec.result_summary:
            parts.append(f"Result: {exec.result_summary}")

        return "\n".join(parts)

    def _ensure_episode_columns(self, table_name: str):
        """
        Best-effort schema evolution: add `outcome` and `agent_id` columns
        to an existing episodes table that predates the outcome-prefilter.

        Delegates to LanceDBHandler.ensure_columns — the direct
        table.add_columns({"agent_id": "string"}) form used here before was
        silently broken on the installed lancedb (its dict values are SQL
        expressions, not type names — "Column string does not exist").
        """
        try:
            self.lancedb.ensure_columns(table_name, {"outcome": "''", "agent_id": "''"})
        except Exception as e:
            logger.debug(f"_ensure_episode_columns skipped: {e}")

    async def _archive_to_lancedb(self, episode: dict, canvas_context: Optional[Dict[str, Any]] = None):
        """Archive episode to LanceDB for semantic search.

        Args:
            episode: Episode dict (id, title, description, summary, etc.)
            canvas_context: Optional canvas_context dict from
                _extract_canvas_context_llm. If it carries a non-empty
                presentation_summary, that summary is concatenated into the
                text passed to LanceDB's embedder (Gap C). This makes the
                summary semantically searchable — previously it sat in
                metadata as a write-only side channel.
        """
        # `is None` — LanceDBConnection.__len__ returns the table count, so a
        # healthy EMPTY database is falsy and truthiness checks skip archival
        # forever (the episodes table is never created to make it truthy).
        if self.lancedb.db is None:
            logger.warning("LanceDB not available, skipping archival")
            return

        try:
            # Combine episode content for embedding
            content_parts = [
                f"Title: {episode.get('title', 'Untitled')}",
                f"Description: {episode.get('description', '')}",
                f"Summary: {episode.get('summary', '')}",
                f"Topics: {', '.join(episode.get('topics', []))}",
            ]

            # Gap C: include canvas summary in the embedded text. Without
            # this, retrieval can't answer "show me episodes where the
            # canvas showed X" — the canvas summary lives in metadata only
            # and never reaches the vector.
            canvas_summary = None
            if canvas_context and isinstance(canvas_context, dict):
                canvas_summary = canvas_context.get("presentation_summary")
            if canvas_summary:
                canvas_type = canvas_context.get("canvas_type", "generic")
                content_parts.append(
                    f"Canvas ({canvas_type}): {canvas_summary}"
                )

            content = "\n".join(content_parts)

            metadata = {
                "episode_id": episode["id"],
                "agent_id": episode["agent_id"],
                "user_id": episode["user_id"],
                "workspace_id": episode["workspace_id"],
                "session_id": episode["session_id"],
                "status": episode["status"],
                "outcome": episode.get("outcome", "unknown"),
                "topics": episode.get("topics", []),
                "maturity_at_time": episode.get("maturity_at_time"),
                "human_intervention_count": episode.get("human_intervention_count", 0),
                "constitutional_score": episode.get("constitutional_score"),
                "type": "episode",
                # Canvas-aware recall (P2 addendum): stamp canvas identity and
                # feedback into metadata so recall_episodes can apply the
                # canvas boost to CANONICAL episodes, not just the
                # agent_episodes mirror. Best-effort — absent when the
                # episode had no canvas/feedback.
                "canvas_id": (canvas_context or {}).get("canvas_id") if isinstance(canvas_context, dict) else None,
                "feedback_score": episode.get("feedback_score"),
            }

            # Create episodes table if it doesn't exist — but DON'T pre-create
            # with the default schema. add_document will infer the schema from
            # the first record, so outcome + agent_id become native top-level
            # filterable columns (required for the outcome prefilter). For
            # existing tables missing those columns, add them best-effort.
            table_name = "episodes"
            if table_name in self.lancedb.db.table_names():
                self._ensure_episode_columns(table_name)
            # If the table doesn't exist, add_document creates it from this record.

            # Add to LanceDB. outcome + agent_id are passed as top-level
            # columns (extra_columns) so LanceDB can prefilter on them
            # natively BEFORE vector search. Storing them only inside the
            # serialized metadata JSON would make the WHERE outcome='...'
            # prefilter impossible (cosine cannot separate pass/fail).
            # to_thread: sync add_document from the loop thread can never
            # embed (embed_text same-thread guard) — archival silently no-op'd.
            await asyncio.to_thread(
                self.lancedb.add_document,
                table_name=table_name,
                text=content,
                source=f"episode:{episode['id']}",
                metadata=metadata,
                user_id=episode["user_id"] or "system",
                extra_columns={
                    "outcome": episode.get("outcome", "unknown"),
                    "agent_id": episode.get("agent_id", ""),
                },
            )

            logger.info(f"Archived episode {episode['id']} to LanceDB")

        except Exception as e:
            logger.error(f"Failed to archive episode to LanceDB: {e}")

    def _fetch_canvas_context(self, session_id: str) -> List[CanvasAudit]:
        """
        Fetch all canvas events for a session during episode creation.

        Args:
            session_id: ChatSession ID

        Returns:
            List of CanvasAudit records ordered by creation time
        """
        try:
            canvases = self.db.query(CanvasAudit).filter(
                CanvasAudit.session_id == session_id
            ).order_by(CanvasAudit.created_at.asc()).all()

            logger.debug(f"Found {len(canvases)} canvas events for session {session_id}")
            return canvases

        except Exception as e:
            logger.error(f"Failed to fetch canvas context for session {session_id}: {e}")
            return []

    def _extract_canvas_context(self, canvas_audits: List[CanvasAudit]) -> Optional[Dict[str, Any]]:
        """
        Extract semantic canvas context from CanvasAudit records.

        Args:
            canvas_audits: List of CanvasAudit records for the session

        Returns:
            Canvas context dict or None if no canvas audits
        """
        if not canvas_audits:
            return None

        # Aggregate canvas types and actions
        canvas_types = set()
        visual_elements = []
        user_interactions = []
        critical_data = {}

        for audit in canvas_audits:
            canvas_types.add((audit.details_json or {}).get("canvas_type"))

            # Extract visual elements from canvas metadata
            metadata = audit.details_json or {}
            if metadata:
                # Check for component type
                component = metadata.get('component', '')
                if component:
                    visual_elements.append(component)

                # Extract critical data points based on canvas type
                canvas_type = metadata.get("canvas_type")
                if canvas_type == 'orchestration':
                    if 'workflow_id' in metadata:
                        critical_data['workflow_id'] = metadata['workflow_id']
                    if 'approval_status' in metadata:
                        critical_data['approval_status'] = metadata['approval_status']

                elif canvas_type == 'sheets':
                    if 'revenue' in metadata:
                        critical_data['revenue'] = metadata['revenue']
                    if 'amount' in metadata:
                        critical_data['amount'] = metadata['amount']

                elif canvas_type == 'terminal':
                    if 'command' in metadata:
                        critical_data['command'] = metadata['command']
                    if 'exit_code' in metadata:
                        critical_data['exit_code'] = metadata['exit_code']

            # Extract user interaction from action
            if audit.action_type:
                interaction_map = {
                    'submit': 'User submitted form',
                    'close': 'User closed canvas',
                    'update': 'User updated canvas content',
                    'execute': 'User executed action',
                    'present': 'Agent presented canvas',
                    'approve': 'User approved',
                    'reject': 'User rejected'
                }
                interaction = interaction_map.get(audit.action_type, f'User action: {audit.action_type}')
                if audit.action_type in ['submit', 'approve', 'reject', 'close']:
                    user_interactions.append(interaction)

        # Build presentation summary
        canvas_type_str = ', '.join(sorted(canvas_types)) if canvas_types else 'unknown'
        visual_elements_str = ', '.join(sorted(set(visual_elements))) if visual_elements else 'elements'

        if visual_elements_str:
            presentation_summary = f"Agent presented {visual_elements_str} on {canvas_type_str} canvas"
        else:
            presentation_summary = f"Agent presented {canvas_type_str} canvas"

        # Build canvas context object
        canvas_context = {
            'canvas_type': list(canvas_types)[0] if len(canvas_types) == 1 else 'generic',
            'presentation_summary': presentation_summary,
            'visual_elements': sorted(set(visual_elements)),
        }

        # Add user interaction (most recent)
        if user_interactions:
            canvas_context['user_interaction'] = user_interactions[-1]

        # Add critical data points
        if critical_data:
            canvas_context['critical_data_points'] = critical_data

        return canvas_context if canvas_context else None

    def _fetch_feedback_context(
        self,
        session_id: str,
        agent_id: str,
        execution_ids: List[str]
    ) -> List[AgentFeedback]:
        """
        Fetch feedback for session/agent during episode creation.

        Queries by agent_execution_id linkage to capture feedback related
        to executions in this session.

        Args:
            session_id: ChatSession ID
            agent_id: Agent ID
            execution_ids: List of AgentExecution IDs in this session

        Returns:
            List of AgentFeedback records
        """
        try:
            if not execution_ids:
                return []

            # Query feedback by agent_execution_id linkage
            feedbacks = self.db.query(AgentFeedback).filter(
                AgentFeedback.agent_id == agent_id,
                AgentFeedback.agent_execution_id.in_(execution_ids)
            ).all()

            logger.debug(f"Found {len(feedbacks)} feedback records for agent {agent_id}")
            return feedbacks

        except Exception as e:
            logger.error(f"Failed to fetch feedback context for session {session_id}: {e}")
            return []

    def _calculate_feedback_score(self, feedbacks: List[AgentFeedback]) -> Optional[float]:
        """
        Calculate aggregate feedback score (-1.0 to 1.0).

        Scoring:
        - thumbs_up: +1.0
        - thumbs_down: -1.0
        - rating 1-5: converted to -1.0 to 1.0 scale

        Args:
            feedbacks: List of AgentFeedback records

        Returns:
            Aggregate score or None if no feedback
        """
        if not feedbacks:
            return None

        try:
            scores = []
            for f in feedbacks:
                if f.feedback_type == "thumbs_up" or f.thumbs_up_down is True:
                    scores.append(1.0)
                elif f.feedback_type == "thumbs_down" or f.thumbs_up_down is False:
                    scores.append(-1.0)
                elif f.feedback_type == "rating" and f.rating:
                    # Convert 1-5 scale to -1.0 to 1.0
                    # 1 -> -1.0, 2 -> -0.5, 3 -> 0.0, 4 -> 0.5, 5 -> 1.0
                    scores.append((f.rating - 3) / 2)

            if not scores:
                return None

            aggregate = sum(scores) / len(scores)
            logger.debug(f"Calculated aggregate feedback score: {aggregate:.2f}")
            return aggregate

        except Exception as e:
            logger.error(f"Failed to calculate feedback score: {e}")
            return None

    async def _extract_canvas_context_llm(
        self,
        canvas_audit: CanvasAudit,
        agent_task: Optional[str] = None,
        outcome: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Extract canvas context with LLM-generated semantic summary.

        Uses CanvasSummaryService to generate rich semantic summaries
        that capture business context, intent, and decision reasoning.

        Wires the previously-unused `_detect_hallucination` and
        `_calculate_semantic_richness` checks so every summary carries a
        `summary_verification` flag:
          - "verified"     — passed hallucination check, acceptable richness
          - "flagged"      — summary references facts not in canvas_state
          - "low_quality"  — too sparse to be useful (may warrant fallback)
          - "unverified"   — LLM path didn't run (metadata fallback)

        Args:
            canvas_audit: CanvasAudit record with canvas metadata
            agent_task: Optional agent task description for context
            outcome: Optional episode outcome ('success'/'failure'/'partial'
                    /'unknown'). When passed, recorded on the canvas_context
                     dict so retrieval can answer "show me canvas summaries
                     that landed during failed runs" — previously the canvas
                     summary and the episode outcome lived in the same row
                     but were never joined. Default None preserves backward
                     compatibility for any caller not yet passing it.

        Returns:
            Canvas context dict with LLM-generated presentation_summary.
        """
        try:
            # Build canvas state from audit metadata
            canvas_state = canvas_audit.details_json or {}

            # Generate LLM summary with 2-second timeout
            presentation_summary = await self.canvas_summary_service.generate_summary(
                canvas_type=(canvas_audit.details_json or {}).get("canvas_type") or "generic",
                canvas_state=canvas_state,
                agent_task=agent_task,
                user_interaction=canvas_audit.action_type,
                timeout_seconds=2
            )

            # === Gap A wiring: verify the summary before trusting it ===
            # The hallucination check is heuristic (workflow-ID presence);
            # it never rejects — only flags. The raw summary is always
            # preserved so downstream consumers can apply their own policy.
            try:
                hallucinated = self.canvas_summary_service._detect_hallucination(
                    presentation_summary, canvas_state
                )
                richness = self.canvas_summary_service._calculate_semantic_richness(
                    presentation_summary
                )
            except Exception as e_check:
                # If a checker itself blows up, fall back to "unverified"
                # rather than dropping the summary on the floor.
                logger.warning(f"Canvas summary checkers failed: {e_check}")
                hallucinated = False
                richness = 0.0

            if hallucinated:
                summary_verification = "flagged"
                logger.warning(
                    f"Canvas summary flagged as hallucinated "
                    f"(canvas_type={(canvas_audit.details_json or {}).get('canvas_type')}); "
                    f"summary preserved but tagged."
                )
            elif richness < 0.2:
                # 0.2 floor = ~2 richness indicators. Tunable.
                summary_verification = "low_quality"
                logger.info(
                    f"Canvas summary low richness ({richness:.2f}); "
                    f"may warrant metadata fallback."
                )
            else:
                summary_verification = "verified"

            # Extract visual elements from canvas state
            visual_elements = []
            if "components" in canvas_state:
                visual_elements = [
                    c.get("type", "element")
                    for c in canvas_state["components"][:5]
                ]

            # Extract user interaction
            interaction_map = {
                "present": "presented to user",
                "submit": "user submitted",
                "close": "user closed",
                "update": "user updated",
                "execute": "user executed"
            }
            user_interaction = interaction_map.get(
                canvas_audit.action_type,
                f"user action: {canvas_audit.action_type}"
            )

            # Extract critical data points
            critical_data = {}
            critical_fields = [
                "workflow_id", "approval_status", "revenue", "amount",
                "priority", "command", "exit_code", "file_path", "language",
                # Sheets-cell/range/chart specific fields
                "cell", "formula", "range", "row_count", "col_count",
                "chart_type", "data_range", "title"
            ]
            for field in critical_fields:
                if field in canvas_state:
                    critical_data[field] = canvas_state[field]

            return {
                "canvas_type": (canvas_audit.details_json or {}).get("canvas_type") or "generic",
                "presentation_summary": presentation_summary,
                "summary_verification": summary_verification,
                "summary_richness": round(richness, 3),
                "outcome": outcome,
                "visual_elements": visual_elements,
                "user_interaction": user_interaction,
                "critical_data_points": critical_data,
                "summary_source": "llm"
            }

        except Exception as e:
            logger.error(f"LLM canvas context extraction failed: {e}")
            # Fallback to metadata extraction. Mark verification as
            # "unverified" — we never ran the LLM, so no check applies.
            # outcome is still threaded through so downstream retrieval
            # works regardless of which summary path fired.
            ctx = self._extract_canvas_context_metadata(canvas_audit, agent_task)
            ctx["summary_verification"] = "unverified"
            ctx["outcome"] = outcome
            return ctx

    def _extract_canvas_context_metadata(
        self,
        canvas_audit: CanvasAudit,
        agent_task: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Fallback to metadata extraction (Phase 20 behavior).
        """
        # Use existing _extract_canvas_context logic
        result = self._extract_canvas_context([canvas_audit])
        result["summary_source"] = "metadata"
        return result

    def _extract_canvas_context(self, canvas_audits: List[CanvasAudit]) -> Dict[str, Any]:
        """
        Extract semantic canvas context from CanvasAudit records.

        Transforms raw canvas audit events into structured semantic context
        that captures WHAT was presented and WHY it matters for AI understanding.

        Args:
            canvas_audits: List of CanvasAudit records from _fetch_canvas_context

        Returns:
            Structured canvas context dict with schema:
            {
                "canvas_type": str,
                "presentation_summary": str,
                "visual_elements": List[str],
                "user_interaction": str,
                "critical_data_points": dict
            }
        """
        if not canvas_audits:
            return {}

        try:
            # For now, use the first (most recent) canvas audit
            # Future: aggregate multiple canvases into combined context
            audit = canvas_audits[0]

            # Extract details from JSON. After the CanvasAudit schema
            # refactor, all business fields (canvas_type, component_name,
            # workflow_id, etc.) are flat keys inside details_json — no
            # more nested "audit_metadata" sub-dict.
            details = audit.details_json or {}

            # Base context structure
            context = {
                "canvas_type": details.get("canvas_type", "generic"),
                "presentation_summary": f"Agent presented {details.get('component_name', 'canvas')}",
                "visual_elements": [],
                "user_interaction": "",
                "critical_data_points": {}
            }

            # Build presentation summary
            if details.get("component_name"):
                context["presentation_summary"] = f"Agent presented {details['component_name']}"

            # Extract visual elements
            if details.get("component_name"):
                context["visual_elements"].append(details["component_name"])

            # Extract user interaction from action_type
            action = audit.action_type or details.get("action")
            if action:
                interaction_map = {
                    "present": "presented to user",
                    "submit": "user submitted",
                    "close": "user closed",
                    "update": "user updated",
                    "execute": "user executed"
                }
                context["user_interaction"] = interaction_map.get(
                    action,
                    f"user performed {action}"
                )

            # Extract critical data points from details_json (flat)
            # Business logic fields that agents need for reasoning
            critical_fields = [
                "workflow_id", "approval_status", "revenue", "amount",
                "priority", "command", "exit_code", "file_path", "language",
                "subject", "recipient", "word_count", "title"
            ]
            for field in critical_fields:
                if field in details:
                    context["critical_data_points"][field] = details[field]

            logger.debug(f"Extracted canvas context: {context['canvas_type']}")
            return context

        except Exception as e:
            logger.error(f"Failed to extract canvas context: {e}")
            return {}

    def _filter_canvas_context_detail(
        self,
        context: Dict[str, Any],
        detail_level: str = "summary"
    ) -> Dict[str, Any]:
        """
        Filter canvas context by detail level for progressive disclosure.

        Args:
            context: Full canvas context dict from _extract_canvas_context
            detail_level: One of "summary" (default), "standard", "full"

        Returns:
            Filtered context dict based on detail level:
            - summary: presentation_summary only (~50 tokens)
            - standard: summary + critical_data_points (~200 tokens)
            - full: all fields including visual_elements (~500 tokens)
        """
        if not context:
            return {}

        try:
            if detail_level == "summary":
                # Minimal context for quick scanning
                return {
                    "canvas_type": context.get("canvas_type", "unknown"),
                    "presentation_summary": context.get("presentation_summary", "")
                }

            elif detail_level == "standard":
                # Summary + business-critical data
                return {
                    "canvas_type": context.get("canvas_type", "unknown"),
                    "presentation_summary": context.get("presentation_summary", ""),
                    "critical_data_points": context.get("critical_data_points", {})
                }

            elif detail_level == "full":
                # Complete context including visual elements
                return context

            else:
                # Default to summary for unknown levels
                logger.warning(f"Unknown detail level: {detail_level}, using summary")
                return self._filter_canvas_context_detail(context, "summary")

        except Exception as e:
            logger.error(f"Failed to filter canvas context: {e}")
            return {}

    # ========================================================================
    # Supervision Episode Creation
    # ========================================================================

    async def create_supervision_episode(
        self,
        supervision_session: SupervisionSession,
        agent_execution: AgentExecution,
        db: Session
    ) -> Optional[Any]:
        """
        Create episode from completed supervision session.

        Captures:
        - Agent actions and decisions
        - Human interventions and guidance
        - Supervisor ratings and feedback
        - Confidence boost impact

        Args:
            supervision_session: Completed supervision session
            agent_execution: Associated agent execution
            db: Database session

        Returns:
            Created Episode object or None
        """
        try:
            # Extract intervention types
            intervention_types = []
            if supervision_session.interventions:
                for intervention in supervision_session.interventions:
                    intervention_type = intervention.get("type", "unknown")
                    if intervention_type not in intervention_types:
                        intervention_types.append(intervention_type)

            # Format agent actions
            agent_actions_content = self._format_agent_actions(
                supervision_session.interventions,
                agent_execution
            )

            # Format interventions
            interventions_content = self._format_interventions(
                supervision_session.interventions
            )

            # Format supervision outcome
            outcome_content = self._format_supervision_outcome(supervision_session)

            # Create episode (using SimpleNamespace since Episode model is not in DB schema)
            episode = SimpleNamespace(
                id=str(uuid.uuid4()),
                title=f"Supervision Session: {supervision_session.agent_name}",
                description=f"Supervised execution session with {supervision_session.intervention_count} interventions",
                summary=f"{supervision_session.agent_name} under supervision - Rating: {supervision_session.supervisor_rating}/5",
                agent_id=supervision_session.agent_id,
                user_id=supervision_session.supervisor_id,
                workspace_id=supervision_session.workspace_id or "default",

                # Link to execution
                execution_ids=[agent_execution.id] if agent_execution else [],

                # Supervision metadata (NEW)
                supervisor_id=supervision_session.supervisor_id,
                supervisor_rating=supervision_session.supervisor_rating,
                supervision_feedback=supervision_session.supervisor_feedback,
                intervention_count=supervision_session.intervention_count,
                intervention_types=intervention_types,

                # Timing
                started_at=supervision_session.started_at,
                ended_at=supervision_session.completed_at,
                duration_seconds=supervision_session.duration_seconds,
                status="completed",

                # Content
                topics=self._extract_supervision_topics(supervision_session, agent_execution),
                entities=self._extract_supervision_entities(supervision_session, agent_execution),
                importance_score=self._calculate_supervision_importance(supervision_session),

                # Graduation fields
                maturity_at_time=AgentStatus.SUPERVISED.value,
                human_intervention_count=supervision_session.intervention_count,
                human_edits=[],
                constitutional_score=None,  # Calculated separately
                world_model_state=self._get_world_model_version()
            )

            # Note: episode is a SimpleNamespace (not a DB model), save manually if needed

            # Persist a REAL AgentEpisode row — the segments below reference
            # episode.id (FK to agent_episodes), so the row must exist or they
            # are orphaned; the two-way-learning path (retrieval, graduation
            # metrics) reads episodes from this table. The namespace keeps the
            # title/description/summary/user_id shape used by the LanceDB
            # archive below.
            from core.models import AgentEpisode
            episode_row = AgentEpisode(
                id=episode.id,
                agent_id=episode.agent_id,
                tenant_id=getattr(supervision_session, "tenant_id", None) or "default",
                execution_id=episode.execution_ids[0] if episode.execution_ids else None,
                workspace_id=episode.workspace_id,
                task_description=episode.title,
                maturity_at_time=AgentStatus.SUPERVISED.value,
                supervisor_id=episode.supervisor_id,
                supervisor_rating=episode.supervisor_rating,
                supervision_feedback=episode.supervision_feedback,
                intervention_types=episode.intervention_types,
                human_intervention_count=episode.human_intervention_count,
                outcome="success" if (supervision_session.supervisor_rating or 3) >= 3 else "failure",
                success=(supervision_session.supervisor_rating or 3) >= 3,
                status="completed",
                started_at=supervision_session.started_at,
                completed_at=supervision_session.completed_at,
                duration_seconds=supervision_session.duration_seconds,
                topics=episode.topics,
                entities=episode.entities,
                importance_score=episode.importance_score,
                metadata_json={
                    "source": "supervision_session",
                    "supervision_session_id": supervision_session.id,
                    "human_edits": [],
                    "world_model_state": episode.world_model_state,
                    "title": episode.title,
                    "description": episode.description,
                    "summary": episode.summary,
                },
            )
            db.add(episode_row)

            # Create segments
            segment_order = 0

            # Agent actions segment
            if agent_actions_content:
                actions_segment = EpisodeSegment(
                    id=str(uuid.uuid4()),
                    episode_id=episode.id,
                    segment_type="execution",
                    sequence_order=segment_order,
                    content=agent_actions_content,
                    content_summary=f"Agent execution with {supervision_session.intervention_count} interventions",
                    source_type="supervision_session",
                    source_id=supervision_session.id
                )
                db.add(actions_segment)
                segment_order += 1

            # Interventions segment
            if interventions_content:
                interventions_segment = EpisodeSegment(
                    id=str(uuid.uuid4()),
                    episode_id=episode.id,
                    segment_type="intervention",
                    sequence_order=segment_order,
                    content=interventions_content,
                    content_summary=f"{supervision_session.intervention_count} supervisor interventions: {', '.join(intervention_types)}",
                    source_type="supervision_session",
                    source_id=supervision_session.id
                )
                db.add(interventions_segment)
                segment_order += 1

            # Outcome segment
            if outcome_content:
                outcome_segment = EpisodeSegment(
                    id=str(uuid.uuid4()),
                    episode_id=episode.id,
                    segment_type="reflection",
                    sequence_order=segment_order,
                    content=outcome_content,
                    content_summary=f"Session rated {supervision_session.supervisor_rating}/5 by supervisor",
                    source_type="supervision_session",
                    source_id=supervision_session.id
                )
                db.add(outcome_segment)

            db.commit()

            # Archive to LanceDB
            await self._archive_supervision_episode_to_lancedb(episode)

            logger.info(
                f"Created supervision episode {episode.id} from session {supervision_session.id}"
            )

            return episode

        except Exception as e:
            logger.error(f"Failed to create supervision episode: {e}")
            db.rollback()
            return None

    def _format_agent_actions(
        self,
        interventions: List[Dict[str, Any]],
        execution: AgentExecution
    ) -> str:
        """Format agent actions during supervision"""
        parts = []

        if execution:
            task_desc = getattr(execution, 'task_description', None) or \
                       getattr(execution, 'input_summary', None) or 'Unknown task'
            parts.append(f"Task: {task_desc}")
            parts.append(f"Status: {execution.status}")

            if execution.input_summary:
                parts.append(f"Input: {execution.input_summary}")

            if execution.result_summary:
                parts.append(f"Output: {execution.result_summary}")

        if interventions:
            parts.append(f"\nActions during supervision:")
            parts.append(f"Total interventions: {len(interventions)}")

        return "\n".join(parts) if parts else "No agent actions recorded"

    def _format_interventions(self, interventions: List[Dict[str, Any]]) -> str:
        """Format supervisor interventions"""
        if not interventions:
            return "No interventions"

        parts = []
        for i, intervention in enumerate(interventions, 1):
            timestamp = intervention.get("timestamp", "Unknown time")
            int_type = intervention.get("type", "unknown")
            guidance = intervention.get("guidance", "")

            parts.append(f"{i}. [{int_type}] at {timestamp}")
            if guidance:
                parts.append(f"   Guidance: {guidance}")

        return "\n".join(parts)

    def _format_supervision_outcome(self, session: SupervisionSession) -> str:
        """Format supervision session outcome"""
        parts = []

        parts.append(f"Session completed: {session.completed_at or 'Unknown'}")
        parts.append(f"Duration: {session.duration_seconds}s" if session.duration_seconds else "Duration: Unknown")
        parts.append(f"Supervisor Rating: {session.supervisor_rating}/5")

        if session.supervisor_feedback:
            parts.append(f"Feedback: {session.supervisor_feedback}")

        confidence_boost = getattr(session, 'confidence_boost', None)
        if confidence_boost:
            parts.append(f"Confidence Boost: +{confidence_boost:.3f}")

        return "\n".join(parts)

    def _extract_supervision_topics(
        self,
        session: SupervisionSession,
        execution: AgentExecution
    ) -> List[str]:
        """Extract topics from supervision session"""
        # Intervention-derived topics are the highest-signal items — keep
        # them all and never let the keyword-derived topics push them out
        # via the trailing [:5] truncation.
        intervention_topics = set()
        if session.interventions:
            for intervention in session.interventions:
                int_type = intervention.get("type", "")
                if int_type and int_type != "unknown":
                    intervention_topics.add(f"intervention_{int_type}")

        other_topics = set()

        # Extract from agent name
        if session.agent_name:
            words = session.agent_name.lower().split()
            other_topics.update([w for w in words if len(w) > 4])

        # Extract from execution
        if execution:
            task_desc = getattr(execution, 'task_description', None) or \
                       getattr(execution, 'input_summary', None)
            if task_desc:
                words = task_desc.lower().split()
                other_topics.update([w for w in words if len(w) > 4][:3])

        # Combine: interventions first (preserved), then keyword topics,
        # truncated to the overall cap of 5.
        combined = list(intervention_topics) + list(other_topics)
        return combined[:5]

    def _extract_supervision_entities(
        self,
        session: SupervisionSession,
        execution: AgentExecution
    ) -> List[str]:
        """Extract entities from supervision session"""
        entities = set()

        # Add session ID as entity
        entities.add(f"session:{session.id}")

        # Add agent ID as entity
        entities.add(f"agent:{session.agent_id}")

        # Add supervisor ID as entity
        if session.supervisor_id:
            entities.add(f"supervisor:{session.supervisor_id}")

        return list(entities)

    def _calculate_supervision_importance(self, session: SupervisionSession) -> float:
        """
        Calculate episode importance score based on supervision quality.

        Higher importance for:
        - High supervisor ratings (4-5 stars)
        - Low intervention count
        - Positive feedback

        Returns:
            Importance score (0.0 to 1.0)
        """
        # Base score
        score = 0.5

        # Rating boost: 5 stars = +0.3, 1 star = -0.2
        if session.supervisor_rating:
            rating_boost = (session.supervisor_rating - 3) * 0.15
            score += rating_boost

        # Intervention penalty: fewer interventions = higher score
        if session.intervention_count == 0:
            score += 0.2  # Perfect execution
        elif session.intervention_count <= 2:
            score += 0.1  # Minimal intervention
        elif session.intervention_count > 5:
            score -= 0.1  # Many interventions

        # Clamp to [0, 1]
        return max(0.0, min(1.0, score))

    async def _archive_supervision_episode_to_lancedb(self, episode: Any):
        """Archive supervision episode to LanceDB for semantic search"""
        # `is None` — a healthy empty DB is falsy (see note above)
        if self.lancedb.db is None:
            logger.warning("LanceDB not available, skipping archival")
            return

        try:
            # Combine episode content for embedding
            content = f"""
Title: {episode.title}
Description: {episode.description}
Summary: {episode.summary}
Supervisor Rating: {episode.supervisor_rating}/5
Interventions: {episode.intervention_count}
Topics: {', '.join(episode.topics)}
            """.strip()

            metadata = {
                "episode_id": episode.id,
                "agent_id": episode.agent_id,
                "user_id": episode.user_id,
                "workspace_id": episode.workspace_id,
                "status": episode.status,
                "topics": episode.topics,
                "maturity_at_time": episode.maturity_at_time,
                "human_intervention_count": episode.human_intervention_count,
                "constitutional_score": episode.constitutional_score,
                "supervisor_rating": episode.supervisor_rating,
                "intervention_count": episode.intervention_count,
                "intervention_types": episode.intervention_types,
                "type": "supervision_episode"
            }

            # Create episodes table if it doesn't exist — but DON'T pre-create
            # with the default schema. add_document will infer the schema from
            # the first record, so outcome + agent_id become native top-level
            # filterable columns (required for the outcome prefilter). For
            # existing tables missing those columns, add them best-effort.
            table_name = "episodes"
            if table_name in self.lancedb.db.table_names():
                self._ensure_episode_columns(table_name)
            # If the table doesn't exist, add_document creates it from this record.

            # Add to LanceDB (to_thread — see note above)
            await asyncio.to_thread(
                self.lancedb.add_document,
                table_name=table_name,
                text=content,
                source=f"supervision_episode:{episode.id}",
                metadata=metadata,
                user_id=episode.user_id or "system",
            )

            logger.info(f"Archived supervision episode {episode.id} to LanceDB")

        except Exception as e:
            logger.error(f"Failed to archive supervision episode to LanceDB: {e}")

    # ========================================================================
    # Skill-Aware Episode Segmentation (NEW)
    # ========================================================================

    def extract_skill_metadata(self, context_data: dict) -> dict:
        """
        Extract relevant metadata from skill execution context.

        Args:
            context_data: Skill execution context data

        Returns:
            Extracted metadata dict
        """
        return {
            "skill_name": context_data.get("skill_name"),
            "skill_source": context_data.get("skill_source", "community"),
            "execution_successful": context_data.get("error_type") is None,
            "execution_time": context_data.get("execution_time", 0),
            "input_hash": hashlib.sha256(
                str(context_data.get("input_summary", "")).encode()
            ).hexdigest()[:8]
        }

    async def create_skill_episode(
        self,
        agent_id: str,
        skill_name: str,
        inputs: dict,
        result: Any,
        error: Optional[Exception],
        execution_time: float
    ) -> Optional[str]:
        """
        Create episode with skill-specific segmentation.

        Args:
            agent_id: Agent ID executing the skill
            skill_name: Name of the skill
            inputs: Input parameters
            result: Execution result
            error: Exception if execution failed
            execution_time: Execution time in seconds

        Returns:
            Episode segment ID or None
        """
        try:
            context_data = {
                "skill_name": skill_name,
                "skill_source": "community",
                "execution_time": execution_time,
                "input_summary": self._summarize_skill_inputs(inputs),
                "result_summary": str(result)[:200] if result else None,
                "error_type": type(error).__name__ if error else None,
                "error_message": str(error)[:200] if error else None
            }

            # Create skill episode segment
            segment = EpisodeSegment(
                id=str(uuid.uuid4()),
                episode_id=f"skill_{skill_name}_{agent_id[:8]}_{int(datetime.now(timezone.utc).timestamp())}",
                segment_type="skill_execution",
                sequence_order=0,
                content=self._format_skill_content(skill_name, result, error),
                content_summary=f"Skill '{skill_name}' execution - {'Success' if error is None else 'Failed'}",
                source_type="skill_execution",
                source_id=str(uuid.uuid4()),
                metadata=self.extract_skill_metadata(context_data)
            )

            self.db.add(segment)
            self.db.commit()
            self.db.refresh(segment)

            logger.info(f"Created skill episode segment {segment.id} for skill '{skill_name}'")
            return segment.id

        except Exception as e:
            logger.error(f"Failed to create skill episode: {e}")
            self.db.rollback()
            return None

    def _summarize_skill_inputs(self, inputs: dict) -> str:
        """Summarize skill inputs for episode context."""
        if not inputs:
            return "{}"

        summarized = {}
        for key, value in inputs.items():
            value_str = str(value)
            if len(value_str) > 100:
                value_str = value_str[:97] + "..."
            summarized[key] = value_str

        return str(summarized)

    def _format_skill_content(self, skill_name: str, result: Any, error: Optional[Exception]) -> str:
        """Format skill execution content for episode."""
        parts = [f"Skill: {skill_name}"]

        if error:
            parts.append(f"Status: Failed")
            parts.append(f"Error: {type(error).__name__}: {str(error)[:200]}")
        else:
            parts.append(f"Status: Success")
            if result:
                result_str = str(result)[:300]
                parts.append(f"Result: {result_str}")

        return "\n".join(parts)
