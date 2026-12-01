"""
Canvas Context Service - Persists canvas state for agent learning and memory.

Canvas context captures the state of user interactions within a canvas session,
providing rich contextual data for agent learning and continuity across sessions.
"""

from typing import Optional, Dict, Any, List
from datetime import datetime, timezone
import json
import logging
import uuid
from collections import OrderedDict
from sqlalchemy.orm import Session

from core.models import CanvasContext, AgentFeedback, FeedbackStatus

logger = logging.getLogger(__name__)

_EMBEDDING_SERVICE = None

# Profile tokens below this length and these common words carry no
# "same kind of task" signal for cross-canvas similarity. Shape words
# (subject/body/content/title) appear in EVERY serialized canvas and would
# otherwise inflate the union and dilute genuine task overlap.
_PROFILE_STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "please", "can", "you",
    "your", "here", "draft", "email", "from", "was", "are", "have", "has",
    "not", "out", "how", "what", "when", "will", "would", "them", "they",
    "subject", "body", "content", "title", "type", "canvas_edit", "state",
    "com", "best", "regards", "hello",
}


def _tokenize_profile(text: str) -> set:
    """Significant lowercase tokens of a canvas profile text.

    Escaped-whitespace artifacts from JSON dumps (``\\n`` run together with
    the next word) are split first so ``nchandrakant``-style hybrids never
    poison the token sets."""
    import re as _re

    cleaned = (text or "").replace("\\n", " ").replace("\\t", " ").replace("\\r", " ")
    return {
        t for t in _re.findall(r"[a-z0-9]{3,}", cleaned.lower())
        if t not in _PROFILE_STOPWORDS
    }


def profile_similarity(a: str, b: str) -> float:
    """How much two canvas profiles talk about the same kind of task.

    Overlap coefficient ``|A∩B| / min(|A|,|B|)`` over significant tokens —
    the asymmetric-containment measure: a canvas veteran with 21 corrections
    legitimately holds a large vocabulary, and Jaccard's big union would
    bury a genuinely similar current canvas under it (observed live: a
    same-kind dealer draft scored 0.06 by Jaccard against the corrected
    WFS Ltd canvas). One profile being a subset of the other is a STRONG
    same-task signal, not dilution.

    Deterministic and deliberately NOT embedding-based: the LanceDB
    embedding path is not initialized in every deployment (sync embed
    returns None inside the event loop), and co-editor recall must work
    synchronously everywhere. This function is the seam: a vector-based
    scorer can replace it without touching the callers.
    """
    ta, tb = _tokenize_profile(a), _tokenize_profile(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def finalize_ranked_candidates(
    candidates: List[Dict[str, Any]],
    score_fn,
    now: datetime,
    min_score: float,
    limit: int,
) -> List[Dict[str, Any]]:
    """Shared scoring tail for episodic recall: relevance (via ``score_fn``)
    × a 14-day recency half-life (Generative Agents-style relevance×recency;
    corrections are high-importance by definition, so no separate importance
    term), min_score filter, best-first. Mutates nothing — returns new
    dicts with the corrections attached."""
    scored: List[Dict[str, Any]] = []
    for cand in candidates:
        relevance = score_fn(cand)
        if relevance < min_score:
            continue
        latest_ts = cand.get("latest_ts") or now
        age_days = max(0.0, (now - latest_ts).total_seconds()) / 86400.0
        recency = 0.5 ** (age_days / 14.0)
        scored.append({
            "canvas_id": cand["canvas_id"],
            "canvas_type": cand.get("canvas_type"),
            "similarity": round(relevance * recency, 4),
            "relevance": round(relevance, 4),
            "corrections": cand.get("corrections") or [],
        })
    scored.sort(key=lambda e: e["similarity"], reverse=True)
    return scored[:limit]


def _cosine(a, b) -> float:
    """Cosine similarity between two equal-length vectors (lists/arrays)."""
    try:
        import numpy as np

        va, vb = np.asarray(a, dtype="float32"), np.asarray(b, dtype="float32")
        na, nb = float(np.linalg.norm(va)), float(np.linalg.norm(vb))
        if na == 0.0 or nb == 0.0:
            return 0.0
        return float(np.dot(va, vb) / (na * nb))
    except Exception:
        return 0.0


# Profile embeddings, keyed by content hash. Canvas profiles change rarely,
# and the recall fires on every co-editor turn — re-embedding 20 candidates
# of FastEmbed every turn is pure waste, while a bounded cache keeps memory
# flat. Far from an LRU-cache-of-one service: profiles are stable text.
_EMBED_CACHE: "OrderedDict[str, Any]" = OrderedDict()
_EMBED_CACHE_MAX = 256


async def _embed_text_cached(text: str) -> Optional[Any]:
    """FastEmbed vector for ``text`` via the shared EmbeddingService, with a
    content-hash LRU in front. None when embeddings are unavailable."""
    import hashlib

    try:
        key = hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()
        if key in _EMBED_CACHE:
            _EMBED_CACHE.move_to_end(key)
            return _EMBED_CACHE[key]
        svc = await _get_embedding_service()
        if svc is None:
            return None
        vec = await svc.create_fastembed_embedding(text)
        if vec is None:
            return None
        _EMBED_CACHE[key] = vec
        while len(_EMBED_CACHE) > _EMBED_CACHE_MAX:
            _EMBED_CACHE.popitem(last=False)
        return vec
    except Exception as e:
        logger.debug(f"profile embedding skipped: {e}")
        return None


async def _get_embedding_service():
    """The shared EmbeddingService (FastEmbed default: local, 384-dim,
    10-20ms/doc — part of the LanceDB vector ecosystem). None when the
    service or its model is unavailable on this deployment."""
    global _EMBEDDING_SERVICE
    if _EMBEDDING_SERVICE is not None:
        return _EMBEDDING_SERVICE
    try:
        from core.embedding_service import EmbeddingService

        _EMBEDDING_SERVICE = EmbeddingService(provider="fastembed")
        return _EMBEDDING_SERVICE
    except Exception as e:
        logger.debug(f"EmbeddingService unavailable for canvas recall: {e}")
        return None


async def rank_similar_canvas_candidates(
    current_profile: str,
    candidates: List[Dict[str, Any]],
    now: datetime,
    min_score: float = 0.25,
    limit: int = 2,
) -> List[Dict[str, Any]]:
    """Rank episodic-recall candidates SEMANTICALLY when embeddings are
    available (FastEmbed cosine — "enable LanceDB for semantic similarity"),
    falling back to the lexical overlap scorer otherwise. Same relevance ×
    recency tail as the lexical path."""
    score_fn = None
    if candidates:
        try:
            cur_vec = await _embed_text_cached(current_profile)
            if cur_vec is not None:
                cand_vecs = [await _embed_text_cached(c["profile_text"]) for c in candidates]
                if all(v is not None for v in cand_vecs):
                    vec_by_id = {
                        c["canvas_id"]: v for c, v in zip(candidates, cand_vecs)
                    }
                    score_fn = lambda cand: _cosine(
                        cur_vec, vec_by_id[cand["canvas_id"]])
                    logger.debug(
                        "canvas recall: semantic (FastEmbed) scoring over "
                        f"{len(candidates)} candidate(s)")
        except Exception as e:
            logger.debug(f"semantic scoring failed — falling back to lexical: {e}")
    if score_fn is None:
        score_fn = lambda cand: profile_similarity(current_profile, cand["profile_text"])
    return finalize_ranked_candidates(
        candidates, score_fn, now=now, min_score=min_score, limit=limit
    )


class CanvasContextService:
    """Manages canvas context for agent learning and memory."""

    def __init__(self, db: Session, tenant_id: Optional[str] = None):
        """
        Initialize the CanvasContextService.

        Args:
            db: Database session
            tenant_id: Optional tenant ID for multi-tenant filtering
        """
        self.db = db
        self.tenant_id = tenant_id or "default"
        self._context_authority = {}
        self._context_material = {}

    def _read_context_authority(self, canvas_id, user_id):
        """Reuse current Canvas owner/co-editor policy, never entry scope."""
        from core.agent_decision_write_service import _fresh_session
        from core.canvas_authority import CanvasAuthorityError, require_canvas_read, require_canvas_active
        from core.personal_scope import resolve_tenant_id
        from tools.canvas_crud_tool import active_canvas_actor
        with _fresh_session(self.db) as fresh:
            actor = active_canvas_actor(fresh, str(user_id))
            if not actor.get("ok"):
                raise CanvasAuthorityError(str(actor.get("error") or "Current user unavailable"),
                    status_code=int(actor.get("http_status") or 403), code="CANVAS_ACTOR_REFUSED")
            if str(resolve_tenant_id(actor["user"])) != str(self.tenant_id):
                raise CanvasAuthorityError("Current context scope changed", status_code=403,
                                           code="CANVAS_AUTHORITY_CHANGED")
            require_canvas_read(fresh, str(canvas_id), actor)
            require_canvas_active(fresh, str(canvas_id))
            snapshot = {key: actor[key] for key in ("id", "tenant_id", "workspace_id", "status", "is_active")}
            from core.audit_access import resolve_audit_scope
            snapshot["agent_scope"] = resolve_audit_scope(actor["user"])
            snapshot["source_material"] = _canvas_context_source_material(fresh, str(canvas_id))
        self._context_authority[(str(canvas_id), str(user_id))] = snapshot
        return snapshot

    def _guard_context_write(self, canvas_id, user_id, context=None, agent_id=None, *, additional_agent_ids=()):
        """Fence current authority, durable Canvas and exact context material.

        No caller work is flushed, committed or rolled back by a refusal of
        transaction ownership. Receipt/recovery follow-through is separate.
        """
        from sqlalchemy import Text, cast, update
        from core.canvas_authority import CanvasAuthorityError, require_canvas_write
        from core.orm_transaction_ownership import caller_has_orm_writes
        if caller_has_orm_writes(self.db):
            raise CanvasAuthorityError("Finish the caller-owned transaction before changing context",
                status_code=409, code="CALLER_TRANSACTION_OWNED")
        actor = self._context_authority.get((str(canvas_id), str(user_id)))
        if actor is None:
            actor = self._read_context_authority(canvas_id, user_id)
        # Rebinding must authorize BOTH the current learning target and the
        # proposed one; an existing context is never a scope grant for a new id.
        target_agent_ids = {value for value in
            (context.agent_id if context is not None else None, agent_id) if value}
        target_agent_ids.update(value for value in additional_agent_ids if value)
        agent_materials = []
        if target_agent_ids:
            from core.agent_access import scoped_agent_for_scope
            from core.agent_decision_write_service import _fresh_session
            with _fresh_session(self.db) as fresh:
                for target_agent_id in sorted(target_agent_ids):
                    agent = scoped_agent_for_scope(fresh, actor["agent_scope"], str(target_agent_id))
                    if agent is None:
                        raise CanvasAuthorityError("Context agent is not available in your current scope",
                            status_code=404, code="CONTEXT_AGENT_NOT_FOUND")
                    agent_materials.append({name: getattr(agent, name) for name in
                        ("id", "tenant_id", "workspace_id", "status", "user_id")})
        with self.db.no_autoflush:
            require_canvas_write(self.db, str(canvas_id), actor)
            _claim_canvas_context_source(self.db, str(canvas_id), actor["source_material"])
            for agent_material in agent_materials:
                from core.models import AgentRegistry
                predicates = []
                for name, value in agent_material.items():
                    column = getattr(AgentRegistry, name)
                    predicates.append(column.is_(None) if value is None else column == value)
                claimed = self.db.execute(update(AgentRegistry).where(*predicates)
                    .values(updated_at=AgentRegistry.updated_at).execution_options(synchronize_session=False))
                if claimed.rowcount != 1:
                    self.db.rollback()
                    raise CanvasAuthorityError("Context agent changed before write", status_code=409,
                                               code="CONTEXT_AGENT_CHANGED")
            if context is not None:
                snapshot = self._context_material.get(str(context.id))
                if snapshot is None:
                    self.db.rollback()
                    raise CanvasAuthorityError("Context snapshot unavailable", status_code=409, code="STALE_CONTEXT")
                predicates = []
                for name, value in snapshot["identity"].items():
                    column = getattr(CanvasContext, name)
                    predicates.append(column.is_(None) if value is None else column == value)
                for name, value in snapshot["physical"].items():
                    column = getattr(CanvasContext, name)
                    predicates.append(column.is_(None) if value is None else cast(column, Text) == value)
                claimed = self.db.execute(update(CanvasContext).where(*predicates)
                    .values(updated_at=CanvasContext.updated_at).execution_options(synchronize_session=False))
                if claimed.rowcount != 1:
                    self.db.rollback()
                    raise CanvasAuthorityError("Context changed before write", status_code=409, code="STALE_CONTEXT")

    
    def create_context(
        self,
        canvas_id: str,
        canvas_type: str,
        user_id: str,
        agent_id: Optional[str] = None,
        initial_state: Optional[dict] = None,
        *, commit: bool = True, operation_id=None,
    ) -> CanvasContext:
        """Create a new context; optional preparation leaves durability to caller."""
        if commit:
            from core.orm_transaction_ownership import caller_has_orm_writes
            from core.canvas_authority import CanvasAuthorityError
            if caller_has_orm_writes(self.db):
                raise CanvasAuthorityError("Finish caller-owned work before creating context",
                    status_code=409, code="CALLER_TRANSACTION_OWNED")
            result = write_canvas_context_decision(self.db, user_id=user_id, canvas_id=canvas_id,
                kind="create", payload={"canvas_type": canvas_type, "agent_id": agent_id,
                                        "initial_state": initial_state}, operation_id=operation_id)
            return self._context_decision_row(result, canvas_id, user_id)
        self._read_context_authority(canvas_id, user_id)
        return self._create_context_from_snapshot(canvas_id,canvas_type,user_id,
            agent_id=agent_id,initial_state=initial_state,commit=commit)

    def _create_context_from_snapshot(self,canvas_id,canvas_type,user_id,
                                      agent_id=None,initial_state=None,*,commit=True):
        """Complete a just-observed miss without silently adopting a new source."""
        if (str(canvas_id),str(user_id)) not in self._context_authority:
            from core.canvas_authority import CanvasAuthorityError
            raise CanvasAuthorityError("Context creation source unavailable",status_code=409,code="STALE_SOURCE")
        self._guard_context_write(canvas_id, user_id, agent_id=agent_id)
        # The authority/Canvas claims serialize public creators. Recheck absence
        # after acquiring those claims rather than publishing a duplicate from
        # a pre-claim miss. Preserve the peer's row on a losing creation.
        with self.db.no_autoflush:
            appeared = self.db.query(CanvasContext.id).filter(
                CanvasContext.canvas_id == str(canvas_id), CanvasContext.user_id == str(user_id),
                CanvasContext.tenant_id == str(self.tenant_id)).first()
        if appeared is not None:
            from core.canvas_authority import CanvasAuthorityError
            self.db.rollback()
            raise CanvasAuthorityError("Context appeared before creation", status_code=409, code="STALE_CONTEXT")
        context = CanvasContext(
            canvas_id=canvas_id,
            tenant_id=self.tenant_id,
            canvas_type=canvas_type,
            user_id=user_id,
            agent_id=agent_id,
            current_state=initial_state or {}
        )

        self.db.add(context)
        if commit:
            self.db.commit()
            self.db.refresh(context)
        else:
            self.db.flush()
        return context
    
    def get_context(
        self,
        canvas_id: str,
        user_id: str
    ) -> Optional[CanvasContext]:
        """Get existing context for a canvas."""
        from sqlalchemy import Text, cast
        from core.orm_transaction_ownership import caller_has_orm_writes
        self._read_context_authority(canvas_id, user_id)
        fields = ("current_state", "user_corrections", "session_history", "user_preferences")
        with self.db.no_autoflush:
            query = self.db.query(CanvasContext, *[cast(getattr(CanvasContext, name), Text) for name in fields]).filter(
                CanvasContext.canvas_id == str(canvas_id), CanvasContext.user_id == str(user_id),
                CanvasContext.tenant_id == str(self.tenant_id))
            # Refresh clean identities without discarding unrelated caller edits.
            if not caller_has_orm_writes(self.db):
                query = query.populate_existing()
            rows = query.all()
        if len(rows) > 1:
            from core.canvas_authority import CanvasAuthorityError
            raise CanvasAuthorityError("Context is ambiguous", status_code=409, code="CONTEXT_AMBIGUOUS")
        if not rows:
            return None
        context, *raw = rows[0]
        self._context_material[str(context.id)] = {
            "identity": {name: getattr(context, name) for name in
                ("id", "canvas_id", "tenant_id", "user_id", "agent_id", "canvas_type")},
            "physical": dict(zip(fields, raw)),
        }
        return context

    def get_or_create_context(self, canvas_id, canvas_type, user_id, agent_id=None,
                              initial_state=None, *, operation_id=None):
        result = write_canvas_context_decision(self.db, user_id=user_id, canvas_id=canvas_id,
            kind="ensure", payload={"canvas_type": canvas_type, "agent_id": agent_id,
                                    "initial_state": initial_state}, operation_id=operation_id)
        return self._context_decision_row(result, canvas_id, user_id)

    def _context_decision_row(self, result, canvas_id, user_id):
        self._require_context_decision(result)
        from core.canvas_authority import CanvasAuthorityError
        try:
            context = self.get_context(canvas_id, user_id)
        except Exception:
            # The receipt has already crossed its durability boundary. A
            # later read/authority failure cannot turn it into a refusal.
            raise CanvasAuthorityError("Original context readback is unavailable",
                status_code=503, code="COMMITTED_UNVERIFIED") from None
        if context is None or str(context.id) != str(result["data"]["context_id"]):
            from core.canvas_authority import CanvasAuthorityError
            raise CanvasAuthorityError("Original context readback is unavailable",
                status_code=503, code="COMMITTED_UNVERIFIED")
        return context

    @staticmethod
    def _require_context_decision(result):
        if result.get("status") in ("verified", "already_applied"):
            return True
        from core.canvas_authority import CanvasAuthorityError
        raise CanvasAuthorityError("Context operation was not verified",
            status_code=int(result.get("http_status") or 503),
            code=result.get("error_code") or "COMMITTED_UNVERIFIED")

    def bind_context(
        self, canvas_id: str, canvas_type: str, user_id: str,
        agent_id: Optional[str] = None, session_id: Optional[str] = None,
        *, commit: bool = True, operation_id=None,
    ) -> CanvasContext:
        """Bind a scoped hire and durable conversation in one admitted SQL unit.

        The chat reader's existing owner policy is authoritative. The binder
        does not invent an owner or silently reclaim a legacy conversation.
        """
        from types import SimpleNamespace
        from sqlalchemy import Text, cast, select, update
        from core.models import ChatSession
        from core.agent_decision_write_service import _fresh_session
        from core.chat_message_authority import resolve_chat_read_scope
        from core.canvas_authority import CanvasAuthorityError
        from core.orm_transaction_ownership import caller_has_orm_writes
        if caller_has_orm_writes(self.db):
            raise CanvasAuthorityError("Finish the caller-owned transaction before binding context",
                status_code=409,code="CALLER_TRANSACTION_OWNED")
        if commit:
            result = write_canvas_context_decision(self.db, user_id=user_id, canvas_id=canvas_id,
                kind="bind", payload={"canvas_type": canvas_type, "agent_id": agent_id,
                                      "session_id": session_id}, operation_id=operation_id)
            return self._context_decision_row(result, canvas_id, user_id)
        context = self.get_context(canvas_id, user_id)
        session_material = None
        if session_id is not None:
            with _fresh_session(self.db) as fresh:
                decision = resolve_chat_read_scope(fresh, str(session_id), SimpleNamespace(id=str(user_id)))
                if (not decision.get("ok") or not decision.get("durable_session")
                        or decision.get("needs_reclaim")):
                    raise CanvasAuthorityError("Conversation is not currently available to this caller",
                        status_code=int(decision.get("http_status") or 404), code="CONTEXT_CHAT_NOT_FOUND")
                row = fresh.execute(select(ChatSession.id, ChatSession.user_id,
                    ChatSession.channel_id, ChatSession.thread_id, ChatSession.title,
                    ChatSession.message_count, cast(ChatSession.metadata_json, Text).label("raw_metadata"))
                    .where(ChatSession.id == str(session_id))).mappings().first()
                if row is None or str(row["user_id"]) != str(user_id):
                    raise CanvasAuthorityError("Conversation ownership is unverified",
                        status_code=404, code="CONTEXT_CHAT_NOT_FOUND")
                session_material = dict(row)
        try:
            if context is None:
                admitted_source=self._context_authority[(str(canvas_id),str(user_id))]["source_material"]
                source_type=(admitted_source.get("canvas") or admitted_source.get("audit") or {}).get("canvas_type")
                context = self._create_context_from_snapshot(canvas_id, source_type or canvas_type, user_id,
                    agent_id=agent_id,
                    initial_state={"chat_session_id": str(session_id)} if session_id is not None else None,
                    commit=False)
            else:
                self._guard_context_write(canvas_id, user_id, context, agent_id=agent_id)
                if agent_id:
                    context.agent_id = str(agent_id)
                if session_id is not None:
                    context.current_state = {**(context.current_state or {}), "chat_session_id": str(session_id)}
                context.last_activity_at = datetime.now(timezone.utc)
            if session_material is not None:
                predicates=[]
                for name,value in session_material.items():
                    column=cast(ChatSession.metadata_json,Text) if name=="raw_metadata" else getattr(ChatSession,name)
                    predicates.append(column.is_(None) if value is None else column==value)
                with self.db.no_autoflush:
                    claimed=self.db.execute(update(ChatSession).where(*predicates)
                        .values(updated_at=ChatSession.updated_at).execution_options(synchronize_session=False))
                if claimed.rowcount != 1:
                    raise CanvasAuthorityError("Conversation changed before Canvas binding",
                        status_code=409,code="CONTEXT_CHAT_CHANGED")
            if commit:
                self.db.commit()
            else:
                self.db.flush()
            return context
        except CanvasAuthorityError as exc:
            if exc.code != "CALLER_TRANSACTION_OWNED":
                self.db.rollback()
            raise
        except Exception:
            self.db.rollback()
            raise

    def update_state(self, canvas_id, user_id, state_update, *, operation_id=None):
        """Merge state with an original operation receipt."""
        result = write_canvas_context_decision(self.db, user_id=user_id, canvas_id=canvas_id,
            kind="state", payload=state_update, operation_id=operation_id)
        if result.get("http_status") == 404:
            return False
        return self._require_context_decision(result)

    def add_action_to_history(self, canvas_id, user_id, action, *, operation_id=None):
        """Append one history item; a replay never appends another timestamp."""
        result = write_canvas_context_decision(self.db, user_id=user_id, canvas_id=canvas_id,
            kind="history", payload=action, operation_id=operation_id)
        if result.get("http_status") == 404:
            return False
        return self._require_context_decision(result)

    def record_user_correction(
        self,
        canvas_id: str,
        user_id: str,
        original_action: dict,
        corrected_action: dict,
        context_info: Optional[str] = None,
        *, commit: bool = True, operation_id=None, expected_source_audit_id=None,
    ) -> bool:
        """
        Record a user correction for agent learning.
        """
        if commit:
            result=write_canvas_correction_decision(self.db,user_id=user_id,canvas_id=canvas_id,
                original_action=original_action,corrected_action=corrected_action,context_info=context_info,
                operation_id=operation_id,expected_source_audit_id=expected_source_audit_id)
            if result.get('status') in ('verified','already_applied'):
                return True
            from core.canvas_authority import CanvasAuthorityError
            raise CanvasAuthorityError('Correction was not verified',
                status_code=int(result.get('http_status') or 503),code=result.get('error_code') or 'COMMITTED_UNVERIFIED')
        context = self.get_context(canvas_id, user_id)

        if not context:
            return False

        if expected_source_audit_id is not None:
            source=self._context_authority[(str(canvas_id),str(user_id))]['source_material'].get('audit') or {}
            if source.get('id')!=str(expected_source_audit_id):
                from core.canvas_authority import CanvasAuthorityError
                raise CanvasAuthorityError('Correction source changed',status_code=409,code='STALE_SOURCE')
        self._guard_context_write(canvas_id, user_id, context)

        correction_data = {
            "original": original_action,
            "corrected": corrected_action,
            "context": context_info,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

        corrections = list(context.user_corrections or [])
        corrections.append(correction_data)

        context.user_corrections = corrections
        context.last_activity_at = datetime.now(timezone.utc)

        # The context and its primary learning record are one SQL effect.
        # Do not release the admitted User/Canvas/context claims and then
        # append training under authority that may already have been revoked.
        agent_id = context.agent_id
        if agent_id:
            feedback = AgentFeedback(
                agent_id=agent_id,
                user_id=user_id,
                tenant_id=self.tenant_id,
                original_output=str(original_action),
                user_correction=str(corrected_action),
                input_context=f"canvas_id={canvas_id}; {context_info or ''}",
                feedback_type='correction',
                status=FeedbackStatus.PENDING.value if hasattr(FeedbackStatus, 'PENDING') else "pending",
                created_at=datetime.now(timezone.utc),
            )
            self.db.add(feedback)
        # Prepare deterministic SQL learning before releasing the admitted
        # claims. Helper failures abort this unit rather than leave a partial
        # primary correction with a later independently committed lesson.
        try:
            derived = self._prepare_local_correction_learning(
                context, original_action, corrected_action, context_info)
            self.db.flush()
            self._prepared_correction = {
                "context_id": str(context.id),
                "feedback_id": str(feedback.id) if agent_id else None,
                "agent_id": str(agent_id) if agent_id else None,
                **derived,
            }
            return True
        except Exception:
            self.db.rollback()
            raise

    def _after_correction_commit(self, context, original_action, corrected_action, context_info, *, operation_id=None):
        """Schedule only this confirmed original; no raw fallback authority."""
        if not context.agent_id or not operation_id:
            return True
        import asyncio
        from sqlalchemy.orm import sessionmaker
        from core.student_learning_service import distill_and_journal_correction
        factory=sessionmaker(bind=self.db.get_bind(),expire_on_commit=False)
        agent_id,user_id,canvas_id,canvas_type=(context.agent_id,context.user_id,context.canvas_id,context.canvas_type)
        async def follow(allow_model):
            return await distill_and_journal_correction(agent_id,None,None,
                canvas_id=canvas_id,canvas_type=canvas_type,operation_id=operation_id,user_id=user_id,db_factory=factory,allow_model=allow_model)
        try:
            loop=asyncio.get_running_loop()
        except RuntimeError:
            loop=None
        if loop is not None:
            loop.create_task(follow(True))
        else:
            asyncio.run(follow(False))
        return True

    def _prepare_local_correction_learning(
        self, context, original_action, corrected_action, context_info,
    ) -> dict:
        """Prepare deterministic learning in the caller's admitted SQL unit.

        No embedding/model dispatch or independent commit is allowed here.
        Background distillation is deliberately outside this preparation.
        """
        from core.autonomy_policy import reset_autonomy_cycle
        from core.correction_reflection_service import reflect_on_correction
        from core.failure_taxonomy import classify_correction
        from core.incident_eval_service import generate_from_correction
        from core.models import AgentRegistry
        from core.student_learning_service import journal_standing_lesson_entry

        agent_id = context.agent_id
        if agent_id:
            if not reset_autonomy_cycle(self.db, agent_id, "canvas_edit",
                                        reason="canvas correction", commit=False):
                raise RuntimeError("Correction autonomy reset could not be prepared")
            # The shared capability CAS writes SQL directly. Refresh only that
            # configuration before the lesson helper appends to it, otherwise
            # an ORM identity loaded before CAS can erase the reset.
            agent = self.db.get(AgentRegistry, agent_id)
            self.db.expire(agent, ["configuration"])

        original = (original_action.get("content")
                    if isinstance(original_action, dict) else original_action)
        corrected = (corrected_action.get("content")
                     if isinstance(corrected_action, dict) else corrected_action)
        label, _signals = classify_correction(original, corrected)
        snapshot = {"canvas_type": context.canvas_type, "title": None,
                    "content": original} if isinstance(original_action, dict) else {}
        incident = generate_from_correction(
            self.db, self.tenant_id, context.canvas_id, context.canvas_type,
            snapshot=snapshot, original=original, corrected=corrected,
            instruction=context_info, commit=False)
        rule_row = reflect_on_correction(
            self.db, self.tenant_id, context.canvas_id, context.canvas_type,
            original=original, corrected=corrected, taxonomy=label,
            instruction=context_info, commit=False)
        if agent_id and rule_row is not None:
            rule = str((rule_row.steps or [""])[0] or "").strip()
            if rule:
                journal_standing_lesson_entry(
                    self.db, agent_id, rule, source="observation",
                    observation_type="human_correction", commit=False,
                    details={"canvas_id": context.canvas_id,
                             "playbook_id": rule_row.id, "real_time": True})
        return {"incident_id": str(incident.id) if incident is not None else None,
                "playbook_id": str(rule_row.id) if rule_row is not None else None}

    def _current_recall_contexts(self, user_id, *, current_canvas_id=None,
                                 agent_id=None, scan=40, exclude_current=False):
        """Read retained learning only through today's actor and source policy."""
        from core.agent_decision_write_service import _fresh_session
        from core.canvas_authority import CanvasAuthorityError
        from core.personal_scope import resolve_tenant_id
        from core.audit_access import resolve_audit_scope
        from core.agent_access import scoped_agent_for_scope
        from tools.canvas_crud_tool import active_canvas_actor
        with _fresh_session(self.db) as fresh:
            actor = active_canvas_actor(fresh, str(user_id))
            if not actor.get("ok") or str(resolve_tenant_id(actor["user"])) != str(self.tenant_id):
                return []
            scope = resolve_audit_scope(actor["user"])
            live = CanvasContextService(fresh, tenant_id=self.tenant_id)
            if current_canvas_id is not None:
                live._read_context_authority(str(current_canvas_id), str(user_id))
            if agent_id and scoped_agent_for_scope(fresh, scope, str(agent_id)) is None:
                return []
            query = fresh.query(CanvasContext).filter(CanvasContext.user_id == str(user_id),
                CanvasContext.tenant_id == str(self.tenant_id))
            if agent_id:
                query = query.filter(CanvasContext.agent_id == str(agent_id))
            if exclude_current and current_canvas_id is not None:
                query = query.filter(CanvasContext.canvas_id != str(current_canvas_id))
            identities = query.order_by(CanvasContext.last_activity_at.desc().nullslast(),
                CanvasContext.created_at.desc()).limit(scan).all()
            admitted = []
            for candidate in identities:
                try:
                    current = live.get_context(str(candidate.canvas_id), str(user_id))
                    if current is None or current.id != candidate.id:
                        continue
                    if current.agent_id and scoped_agent_for_scope(fresh, scope, str(current.agent_id)) is None:
                        continue
                    # Detach the verified snapshot from the temporary reader;
                    # retained caller identities must not shadow current SQL.
                    fresh.expunge(current)
                    admitted.append(current)
                except CanvasAuthorityError:
                    continue
            return admitted

    def get_similar_canvas_corrections(
        self,
        current_canvas_id: str,
        user_id: str,
        current_profile_text: str,
        current_canvas_type: str = "",
        limit: int = 2,
        scan: int = 25,
        min_score: float = 0.25,
        now: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """EPISODIC recall: corrections the supervisor made on OTHER canvases
        of the same kind, ranked by how similar each canvas is to the current
        one. A human painter reuses what they learned on similar canvases,
        not just the one on the easel; this gives the co-editor that channel
        (the per-agent lesson log is the PROCEDURAL channel; the patterns
        method below is the DISTILLED channel).

        Scoring mirrors Generative Agents' retrieval — relevance × recency:
        relevance is ``profile_similarity`` (deterministic lexical overlap;
        the embedding seam lives there), recency is a 14-day half-life so
        last month's correction outweighs last year's. Corrections are
        high-importance by definition (a supervisor intervened), so no
        separate importance term. Same ``canvas_type`` is required — a sheet
        correction must not steer an email draft.

        Returns [{canvas_id, canvas_type, similarity, corrections:[…]}],
        best first; [] when nothing clears ``min_score``. Fault-isolated.
        """
        try:
            now = now or datetime.now(timezone.utc)
            candidates = self.get_similar_canvas_candidates(
                current_canvas_id, user_id, current_canvas_type, scan=scan, now=now
            )
            scored = finalize_ranked_candidates(
                candidates,
                lambda cand: profile_similarity(current_profile_text, cand["profile_text"]),
                now=now, min_score=min_score, limit=limit,
            )
            return scored
        except Exception as e:
            logger.debug(f"similar-canvas correction recall skipped: {e}")
            return []

    def get_similar_canvas_candidates(
        self,
        current_canvas_id: str,
        user_id: str,
        current_canvas_type: str = "",
        scan: int = 25,
        now: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """UNRANKED episodic-recall candidates: other canvases of the same
        kind that carry supervisor corrections, newest-activity first, each
        with its bounded profile text. Scoring (lexical or embedding) is the
        caller's choice — ``get_similar_canvas_corrections`` scores lexically
        in-process; the async recall path scores with LanceDB-ecosystem
        FastEmbed vectors and falls back to lexical."""
        try:
            now = now or datetime.now(timezone.utc)
            rows = self._current_recall_contexts(user_id, current_canvas_id=current_canvas_id,
                scan=scan, exclude_current=True)

            candidates: List[Dict[str, Any]] = []
            for ctx in rows:
                corrections = [c for c in (ctx.user_corrections or []) if c]
                if not corrections:
                    continue
                if (current_canvas_type
                        and (ctx.canvas_type or "") != current_canvas_type):
                    continue
                latest_ts = self._correction_timestamp(corrections[-1], now)
                candidates.append({
                    "canvas_id": ctx.canvas_id,
                    "canvas_type": ctx.canvas_type,
                    "profile_text": self._canvas_profile_text(ctx),
                    "corrections": corrections[-2:],
                    "latest_ts": latest_ts,
                })
            return candidates
        except Exception as e:
            logger.debug(f"similar-canvas candidate lookup skipped: {e}")
            return []

    @staticmethod
    def _canvas_profile_text(
        ctx: CanvasContext,
        state_bound: int = 300,
        correction_bound: int = 450,
    ) -> str:
        """Bounded text describing what a canvas was about — the comparison
        surface for cross-canvas similarity. Priority order matters: the
        supervisor's corrections carry the strongest task signal (a long
        chat_feedback narrative once crowded them out entirely and the
        recall scored a same-kind dealer draft at 0.06), so corrections get
        their own budget after a small state head. Dict-shaped content
        contributes its VALUES (the actual email text), not its JSON keys —
        shape words carry no task signal."""
        parts: List[str] = [str(ctx.canvas_type or "")]
        state = ctx.current_state if isinstance(ctx.current_state, dict) else {}
        if state:
            parts.append(json.dumps(state, default=str)[:state_bound])
        corrections = [
            c for c in (ctx.user_corrections or [])
            if isinstance(c, dict)
        ]
        for c in corrections[-3:]:
            for key in ("original", "corrected", "context"):
                v = c.get(key)
                if isinstance(v, dict):
                    content = v.get("content")
                    if isinstance(content, dict):
                        parts.append(" ".join(
                            str(x) for x in content.values()
                            if isinstance(x, str)
                        )[:correction_bound])
                    elif content is not None:
                        parts.append(str(content)[:correction_bound])
                elif isinstance(v, str):
                    parts.append(v[:correction_bound])
        return " ".join(p for p in parts if p)

    @staticmethod
    def _correction_timestamp(correction: Dict[str, Any], now: datetime) -> datetime:
        ts = correction.get("timestamp")
        if isinstance(ts, str):
            try:
                return datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except ValueError:
                pass
        return now

    def get_correction_patterns(
        self,
        user_id: str,
        agent_id: Optional[str] = None,
        current_canvas_id: Optional[str] = None,
        scan: int = 40,
    ) -> List[Dict[str, Any]]:
        """DISTILLED recall: recurring patterns across the supervisor's
        corrections on ALL of this user's canvases (optionally one agent's) —
        ExpeL-style insights that transfer across tasks, not tied to one
        canvas. Deterministic field-diff extraction over dict-shaped
        corrections (e.g. an email {to, cc, subject, body}): WHICH fields
        the supervisor changed and in which direction.

        Returns pattern dicts {pattern, count, total} sorted by frequency,
        e.g. ``{"pattern": "filled the empty 'to' field", "count": 3,
        "total": 4}``. Empty list when corrections are unstructured or
        scarce — never guess a pattern from one example.
        """
        try:
            contexts = self._current_recall_contexts(user_id, agent_id=agent_id,
                current_canvas_id=current_canvas_id, scan=scan)

            counts: Dict[str, int] = {}
            total = 0
            for ctx in contexts:
                for c in (ctx.user_corrections or []):
                    c = c if isinstance(c, dict) else {}
                    original = c.get("original")
                    corrected = c.get("corrected")
                    if not (isinstance(original, dict) and isinstance(corrected, dict)):
                        continue
                    oc = original.get("content")
                    cc = corrected.get("content")
                    if not (isinstance(oc, dict) and isinstance(cc, dict)):
                        continue
                    total += 1
                    for field in set(oc) | set(cc):
                        before, after = oc.get(field), cc.get(field)
                        before_s = before.strip() if isinstance(before, str) else ""
                        after_s = after.strip() if isinstance(after, str) else ""
                        if not before_s and after_s:
                            counts[f"filled the empty '{field}' field"] = (
                                counts.get(f"filled the empty '{field}' field", 0) + 1
                            )
                        elif before_s and not after_s:
                            counts[f"cleared the '{field}' field"] = (
                                counts.get(f"cleared the '{field}' field", 0) + 1
                            )
                        elif before_s != after_s:
                            counts[f"rewrote the '{field}' field"] = (
                                counts.get(f"rewrote the '{field}' field", 0) + 1
                            )
            if not total:
                return []
            patterns = [
                {"pattern": p, "count": n, "total": total}
                for p, n in counts.items()
                if n >= 2  # a pattern needs repetition; one example is noise
            ]
            patterns.sort(key=lambda e: e["count"], reverse=True)
            return patterns[:4]
        except Exception as e:
            logger.debug(f"correction pattern extraction skipped: {e}")
            return []

    def get_context_snapshot(
        self,
        canvas_id: str,
        user_id: str
    ) -> dict:
        """
        Get complete context snapshot for agent memory.
        """
        context = self.get_context(canvas_id, user_id)

        if not context:
            return {}

        return {
            "canvas_id": context.canvas_id,
            "canvas_type": context.canvas_type,
            "current_state": context.current_state,
            "recent_actions": (context.session_history or [])[-10:],  # Last 10 actions
            "user_preferences": context.user_preferences,
            "corrections_summary": self._summarize_corrections(context.user_corrections),
            "last_activity": context.last_activity_at.isoformat() if context.last_activity_at else None
        }
    
    def _summarize_corrections(self, corrections: Optional[List[dict]]) -> dict:
        """
        Summarize user corrections into actionable patterns.
        """
        if not corrections:
            return {}

        summary = {
            "total_corrections": len(corrections),
            "common_patterns": []
        }

        pattern_counts = {}
        for correction in corrections:
            orig = correction.get('original', {})
            action = orig.get('action_type', 'unknown') if isinstance(orig, dict) else 'unknown'
            pattern_counts[action] = pattern_counts.get(action, 0) + 1

        summary['common_patterns'] = [
            {'action_type': action, 'count': count}
            for action, count in sorted(pattern_counts.items(), key=lambda x: x[1], reverse=True)
        ]

        return summary
    
    def reset_context(self, canvas_id, user_id, *, operation_id=None):
        """Reset existing context once; later peer state is never reset on replay."""
        result = write_canvas_context_decision(self.db, user_id=user_id, canvas_id=canvas_id,
            kind="reset", payload={}, operation_id=operation_id)
        if result.get("http_status") == 404:
            return False
        return self._require_context_decision(result)

# Feedback mirrors are personal context state, not permission to borrow the
# first context attached to a canvas. Set and clear share these exact claims.
def chat_feedback_context_snapshot(db, *, user_id, tenant_id, canvas_id, input_summary):
    from sqlalchemy import Text, cast
    from core.audit_access import AuditAccessDenied
    key = str(input_summary or "")[:200]
    if not key:
        raise AuditAccessDenied(422, "FEEDBACK_CONTEXT_KEY_REQUIRED", "The reviewed message is required")
    rows = db.query(CanvasContext, cast(CanvasContext.current_state, Text)).filter(
        CanvasContext.canvas_id == str(canvas_id),
        CanvasContext.user_id == str(user_id),
        CanvasContext.tenant_id == str(tenant_id),
    ).all()
    if len(rows) != 1:
        raise AuditAccessDenied(404 if not rows else 409,
            "FEEDBACK_CONTEXT_NOT_FOUND" if not rows else "FEEDBACK_CONTEXT_AMBIGUOUS",
            "The message context is not available in your current account")
    context, raw_state = rows[0]
    if context.current_state is not None and not isinstance(context.current_state, dict):
        raise AuditAccessDenied(409, "FEEDBACK_CONTEXT_MALFORMED", "Refresh the message context before reviewing")
    state = context.current_state or {}
    if state.get("chat_feedback") is not None and not isinstance(state["chat_feedback"], dict):
        raise AuditAccessDenied(409, "FEEDBACK_CONTEXT_MALFORMED", "Refresh the message context before reviewing")
    return {"row": context, "raw_state": raw_state, "key": key}


def chat_feedback_context_material(db, *, context_id, user_id, tenant_id):
    from sqlalchemy import Text, cast
    row = db.query(CanvasContext, cast(CanvasContext.current_state, Text)).filter(
        CanvasContext.id == str(context_id), CanvasContext.user_id == str(user_id),
        CanvasContext.tenant_id == str(tenant_id),
    ).populate_existing().first()
    if row is None:
        return None
    context, raw_state = row
    return {"id": context.id, "canvas_id": context.canvas_id,
            "tenant_id": context.tenant_id, "user_id": context.user_id,
            "agent_id": context.agent_id, "canvas_type": context.canvas_type,
            "current_state": context.current_state, "physical_state": raw_state}


def claim_chat_feedback_context(db, snapshot, value):
    """Apply one message choice, preserving all peer context fields by CAS."""
    import copy
    from sqlalchemy import Text, cast, update
    context, raw = snapshot["row"], snapshot["raw_state"]
    state = copy.deepcopy(context.current_state or {})
    choices = copy.deepcopy(state.get("chat_feedback") or {})
    changed = choices.get(snapshot["key"]) != value
    if changed:
        choices[snapshot["key"]] = value
        state["chat_feedback"] = choices
    predicates = [getattr(CanvasContext, name) == getattr(context, name) for name in (
        "id", "canvas_id", "tenant_id", "user_id", "agent_id", "canvas_type")]
    predicates.append(CanvasContext.current_state.is_(None) if raw is None
                      else cast(CanvasContext.current_state, Text) == raw)
    values = ({"current_state": state} if changed else
              {"current_state": CanvasContext.current_state, "updated_at": CanvasContext.updated_at})
    claimed = db.execute(update(CanvasContext).where(*predicates).values(**values))
    return claimed.rowcount == 1, changed


def write_chat_feedback_decision(db, *, user_id, canvas_id, input_summary,
                                 operation_id=None, expected_actor_id=None):
    """Receipt one owner-scoped clear without changing training history."""
    return _chat_feedback_decision(db, user_id=user_id, canvas_id=canvas_id,
        input_summary=input_summary, operation_id=operation_id, read_only=False, expected_actor_id=expected_actor_id)


def recover_chat_feedback_decision(db, *, user_id, canvas_id, operation_id):
    """Inspect an original clear intent; never clear or restore a choice."""
    return _chat_feedback_decision(db, user_id=user_id, canvas_id=canvas_id,
        input_summary=None, operation_id=operation_id, read_only=True)


def _chat_feedback_decision(db, *, user_id, canvas_id, input_summary,
                            operation_id, read_only, expected_actor_id=None):
    value = None
    from types import SimpleNamespace
    from core.models import UserRole, AuditEventType
    from core.audit_access import AuditAccessDenied
    from core.orm_transaction_ownership import caller_has_orm_writes
    import core.agent_decision_write_service as decisions

    if not read_only and (decisions.caller_work_pending(db) or caller_has_orm_writes(db)):
        return decisions._not_applied("The caller owns unrelated work; no message feedback was changed")
    actor = decisions._resolve_actor(db, SimpleNamespace(id=str(user_id)),
        minimum_role=UserRole.GUEST, authority_label="authenticated feedback")
    if not actor.get("ok"):
        return decisions._actor_refusal(actor)
    if expected_actor_id is not None and str(expected_actor_id) != actor["id"]:
        return decisions._refused("Feedback viewer changed; refresh your account before submitting",
                                 http_status=403, error_code="ACTOR_CHANGED")
    if read_only and not str(operation_id or "").strip():
        return decisions._refused("operation_id is required", http_status=422, error_code="VALIDATION_ERROR")
    try:
        operation_id = decisions._operation_id("canvas-feedback", operation_id)
    except ValueError:
        return decisions._refused("operation_id is malformed", http_status=422,
                                  error_code="VALIDATION_ERROR")
    action = "canvas_chat_feedback_cleared" if value is None else "canvas_chat_feedback_changed"
    digest = decisions._request_digest(action, str(canvas_id), {
        "input_summary": str(input_summary or ""), "value": value})
    base = {"operation_id": operation_id, "schema": decisions.REVIEW_SCHEMA,
            "action": action, "event_type": AuditEventType.UPDATE.value,
            "target_id": str(canvas_id), "request_digest": digest, "actor_id": actor["id"]}
    def resource_check(metadata):
        extra = metadata.get("extra") or {}
        return (type(extra.get("context_id")) is str
                and metadata.get("resource") == "canvas_context:" + extra["context_id"])
    def authority_check(expected):
        return (decisions._feedback_authority_matches(expected, actor)
                and expected["extra"].get("actor_role") == actor["role"])
    def check(expected):
        extra = expected.get("extra") or {}
        if type(extra.get("changed")) is not bool:
            return False
        with decisions._fresh_session(db) as fresh:
            current = chat_feedback_context_material(fresh, context_id=extra["context_id"],
                user_id=actor["id"], tenant_id=actor["tenant_id"])
            return (current is not None and current["canvas_id"] == str(canvas_id)
                    and decisions._state_digest({"context": current, "decision": extra}) == expected["result_digest"])
    def data(expected):
        changed = expected["extra"]["changed"]
        return {"canvas_id": str(canvas_id), "changed": changed,
                "cleared": changed and value is None}
    if read_only:
        from core.models import AuditLog
        observed_receipt = False
        not_found = lambda: decisions._refused("Feedback operation not found", http_status=404,
                                              error_code="NOT_FOUND")
        uncertain = lambda: decisions._committed_unverified(operation_id,
            {"status": "refuted", "audit_id": operation_id}, target_id=str(canvas_id))
        try:
            with decisions._fresh_session(db) as fresh:
                row = fresh.get(AuditLog, operation_id)
                if row is None:
                    own = fresh.query(CanvasContext.id).filter(
                        CanvasContext.canvas_id == str(canvas_id),
                        CanvasContext.user_id == actor["id"],
                        CanvasContext.tenant_id == actor["tenant_id"]).first()
                    return (decisions._effect_unknown(operation_id, str(canvas_id))
                            if own is not None else not_found())
                if (row.user_id != actor["id"] or row.tenant_id != actor["tenant_id"]
                        or row.action != action):
                    return not_found()
                observed_receipt = True
                try:
                    metadata = json.loads(row.metadata_json or "{}")
                except (TypeError, ValueError):
                    metadata = None
                if not isinstance(metadata, dict):
                    return uncertain()
                if metadata.get("target_id") != str(canvas_id):
                    return not_found()
                expected = decisions._expected_from_metadata(metadata, operation_id=operation_id)
                if (expected["schema"] != decisions.REVIEW_SCHEMA or expected["action"] != action
                        or decisions._verify_audit(fresh, expected)["status"] != "verified"
                        or not resource_check(metadata) or not authority_check(expected)):
                    return uncertain()
                result = decisions._replay(fresh, operation_id, expected, authority=actor,
                    target_check=check, success_data=data, authority_check=authority_check,
                    resource_check=resource_check)
                if result is None:
                    return uncertain()
                if result.get("status") == "already_applied":
                    current = decisions._resolve_actor(fresh, SimpleNamespace(id=str(user_id)),
                        minimum_role=UserRole.GUEST, authority_label="authenticated feedback")
                    binding = ("id", "role", "status", "raw_tenant_id", "raw_workspace_id")
                    if not current.get("ok") or any(current.get(key) != actor.get(key) for key in binding):
                        return uncertain()
                if result.get("data") and not result["data"].get("changed"):
                    result["data"]["verification"]["effect"] = "none"
                return result
        except Exception as exc:
            logger.warning("Message feedback recovery unavailable: operation_id=%s error_class=%s",
                           operation_id, type(exc).__name__)
            return (uncertain() if observed_receipt
                    else decisions._effect_unknown(operation_id, str(canvas_id)))
    replay = decisions._replay(db, operation_id, base, authority=actor,
        target_check=check, success_data=data, authority_check=authority_check,
        resource_check=resource_check)
    if replay is not None:
        if replay.get("data") and not replay["data"].get("changed"):
            replay["data"]["verification"]["effect"] = "none"
        return replay
    try:
        with decisions._fresh_session(db) as fresh:
            snapshot = chat_feedback_context_snapshot(fresh, user_id=actor["id"],
                tenant_id=actor["tenant_id"], canvas_id=canvas_id, input_summary=input_summary)
        context = snapshot["row"]
        prior = {"id": context.id, "canvas_id": context.canvas_id, "user_id": context.user_id,
                 "tenant_id": context.tenant_id, "state": context.current_state,
                 "physical_state": snapshot["raw_state"]}
        if not decisions._claim_actor(db, actor):
            db.rollback()
            return decisions._conflict("Message feedback authority changed", code="AUTHORITY_CHANGED")
        claimed, changed = claim_chat_feedback_context(db, snapshot, value)
        if not claimed:
            db.rollback()
            return decisions._conflict("Message feedback context changed", code="STALE_CONTEXT")
        extra = {"context_id": str(context.id), "actor_workspace_id": actor["raw_workspace_id"],
                 "actor_tenant_id": actor["raw_tenant_id"], "actor_status": actor["status"],
                 "actor_role": actor["role"], "changed": changed}
        material = chat_feedback_context_material(db, context_id=context.id,
            user_id=actor["id"], tenant_id=actor["tenant_id"])
        expected = {**base, "target_tenant_id": context.tenant_id, "target_workspace_id": None,
            "agent_name": "Canvas feedback", "prior_status": "present",
            "result_status": "changed" if changed else "no_change",
            "prior_digest": decisions._state_digest(prior),
            "result_digest": decisions._state_digest({"context": material, "decision": extra}),
            "actor_role": actor["role"], "tenant_id": actor["tenant_id"],
            "resource": "canvas_context:" + str(context.id), "extra": extra}
    except AuditAccessDenied as exc:
        db.rollback()
        return decisions._refused(exc.message, http_status=exc.status_code, error_code=exc.code)
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            return decisions._effect_unknown(operation_id, str(canvas_id))
        logger.warning("Message feedback preparation failed: error_class=%s", type(exc).__name__)
        return decisions._not_applied("Message feedback was rolled back; no choice was changed")
    try:
        result = decisions._commit_and_verify(db, expected=expected,
            audit_row=decisions._audit_row(expected=expected, actor=actor),
            target_check=lambda: check(expected), success_data=data(expected), authority=actor,
            replay_check=check, replay_data=data, authority_check=authority_check,
            resource_check=resource_check)
    except Exception:
        return decisions._effect_unknown(operation_id, str(canvas_id))
    if result.get("data") and not result["data"].get("changed"):
        result["data"]["verification"]["effect"] = "none"
    return result



def _canvas_context_source_material(db, canvas_id):
    """Physical source snapshot, including the exact newest audit generation.

    This supplements the shared ownership claim; it is not a new authority
    policy. SQL NULL and JSON null remain different source material. Physical
    timestamps avoid SQLite server-default versus bound-datetime formatting
    aliases. updated_at is excluded because the existing authority fence itself
    touches it; content, editor state, creation time and latest audit remain bound.
    """
    from sqlalchemy import select, cast, Text, desc
    from sqlalchemy.sql.sqltypes import JSON, DateTime
    from core.models import Canvas, CanvasAudit
    def columns(model):
        return [cast(c,Text).label(c.name)
                if isinstance(c.type,(JSON,DateTime)) or isinstance(getattr(c.type,"impl",None),JSON) else c
                for c in model.__table__.columns if c.name != "updated_at"]
    canvas=db.execute(select(*columns(Canvas)).where(Canvas.id==str(canvas_id))).mappings().first()
    latest=db.execute(select(*columns(CanvasAudit)).where(CanvasAudit.canvas_id==str(canvas_id))
        .order_by(desc(CanvasAudit.created_at),desc(CanvasAudit.id)).limit(1)).mappings().first()
    return {"canvas":dict(canvas) if canvas is not None else None,
            "audit":dict(latest) if latest is not None else None}


def _claim_canvas_context_source(db, canvas_id, snapshot):
    from sqlalchemy import update, cast, Text
    from sqlalchemy.sql.sqltypes import JSON, DateTime
    from core.models import Canvas, CanvasAudit
    from core.canvas_authority import CanvasAuthorityError
    def stale():
        db.rollback()
        raise CanvasAuthorityError("Canvas source changed before context write",
                                   status_code=409,code="STALE_SOURCE")
    for key,model in (("canvas",Canvas),("audit",CanvasAudit)):
        material=snapshot.get(key)
        if material is None:
            continue
        predicates=[]
        for column in model.__table__.columns:
            if column.name not in material:
                continue
            value=material[column.name]
            expression=(cast(column,Text) if isinstance(column.type,(JSON,DateTime))
                        or isinstance(getattr(column.type,"impl",None),JSON) else column)
            predicates.append(expression.is_(None) if value is None else expression==value)
        no_op={"id":model.__table__.c.id}
        if "updated_at" in model.__table__.c:
            no_op["updated_at"]=model.__table__.c.updated_at
        result=db.execute(update(model).where(*predicates).values(**no_op)
                          .execution_options(synchronize_session=False))
        if result.rowcount!=1:
            stale()
    # The exact prior audit row may still exist after a new audit was appended.
    # Compare the current latest source AFTER acquiring the existing write
    # fence; do not silently adopt a newer generation as the authorized input.
    if _canvas_context_source_material(db,canvas_id)!=snapshot:
        stale()

def _correction_result_material(db, locator):
    """Private exact SQL readback; only its keyed digest enters the receipt."""
    from sqlalchemy import select, cast, Text
    from sqlalchemy.sql.sqltypes import JSON
    from core.models import AgentRegistry, IncidentEval, Playbook
    from datetime import datetime, timezone
    models = {'context_id': CanvasContext, 'feedback_id': AgentFeedback,
              'incident_id': IncidentEval, 'playbook_id': Playbook, 'agent_id': AgentRegistry}
    result = {}
    for key, model in models.items():
        identity = locator.get(key)
        if identity is None:
            result[key] = None
            continue
        columns = [cast(c, Text).label(c.name)
                   if isinstance(c.type, JSON) or isinstance(getattr(c.type,"impl",None),JSON) else c
                   for c in model.__table__.columns]
        row = db.execute(select(*columns).where(model.id == str(identity))).mappings().first()
        if row is None:
            return None
        result[key] = {name: (value.replace(tzinfo=timezone.utc).isoformat()
                             if isinstance(value, datetime) and value.tzinfo is None
                             else value.astimezone(timezone.utc).isoformat()
                             if isinstance(value, datetime) else value)
                       for name, value in row.items()}
    context=result.get("context_id")
    if context is not None:
        result["canvas_source"]=_canvas_context_source_material(db,context["canvas_id"])
    return result


def write_canvas_correction_decision(db, *, user_id, canvas_id, original_action=None,
                                     corrected_action=None, context_info=None,
                                     operation_id=None, read_only=False, expected_source_audit_id=None):
    """One original manual lesson operation, reusing the sealed decision frame.

    This certifies the local SQL correction unit. It does not turn manual text
    into an audited execution, or certify the separate model distillation.
    """
    from types import SimpleNamespace
    from core.models import UserRole, AuditLog, AuditEventType
    from core.canvas_authority import CanvasAuthorityError
    from core.orm_transaction_ownership import caller_has_orm_writes
    import core.agent_decision_write_service as decisions

    if not read_only and (decisions.caller_work_pending(db) or caller_has_orm_writes(db)):
        return decisions._not_applied('Finish caller-owned work before recording a correction')
    actor = decisions._resolve_actor(db, SimpleNamespace(id=str(user_id)),
        minimum_role=UserRole.GUEST, authority_label='authenticated Canvas correction')
    if not actor.get('ok'):
        return decisions._actor_refusal(actor)
    if read_only and not str(operation_id or '').strip():
        return decisions._refused('operation_id is required',http_status=422,error_code='VALIDATION_ERROR')
    try:
        operation_id = decisions._operation_id('canvas-correction', operation_id)
    except ValueError:
        return decisions._refused('operation_id is malformed',http_status=422,error_code='VALIDATION_ERROR')
    action = 'canvas_context_corrected'
    request_material={'original':original_action,'corrected':corrected_action,'context':context_info}
    if expected_source_audit_id is not None:request_material['source_audit_id']=str(expected_source_audit_id)
    base = {'operation_id':operation_id,'schema':decisions.REVIEW_SCHEMA,'action':action,
            'event_type':AuditEventType.UPDATE.value,'target_id':str(canvas_id),
            'actor_id':actor['id'],'request_digest':decisions._request_digest(action,str(canvas_id),
                request_material)}
    service = CanvasContextService(db, tenant_id=actor['tenant_id'])
    def authority_check(expected):
        return (decisions._feedback_authority_matches(expected,actor)
                and expected['extra'].get('actor_role')==actor['role'])
    def resource_check(metadata):
        locator=(metadata.get('extra') or {}).get('locator') or {}
        return (isinstance(locator.get('context_id'),str)
                and metadata.get('resource')=='canvas_context:'+locator['context_id'])
    def check(expected):
        with decisions._fresh_session(db) as fresh:
            live=CanvasContextService(fresh,tenant_id=actor['tenant_id'])
            context=live.get_context(str(canvas_id),actor['id'])
            locator=expected['extra']['locator']
            if context is None or str(context.id)!=locator['context_id']:
                return False
            from core.canvas_correction_followthrough import intent_matches,child_matches
            if not intent_matches(fresh,expected):return False
            material=_correction_result_material(fresh,locator)
            current=decisions._resolve_actor(fresh,SimpleNamespace(id=actor['id']),minimum_role=UserRole.GUEST,
                authority_label='original correction readback')
            if not current.get('ok') or not decisions._feedback_authority_matches(expected,current):return False
            return ((material is not None and decisions._state_digest(
                {'state':material,'decision':expected['extra']})==expected['result_digest']) or child_matches(fresh,expected))
    def data(expected,prepared=False):
        from core.canvas_correction_followthrough import status
        if prepared:
            followthrough_status='pending' if expected['extra'].get('followthrough') else 'separate_unverified'
        else:
            with decisions._fresh_session(db) as fresh:
                followthrough_status=status(fresh,expected)
        return {'canvas_id':str(canvas_id),'correction_recorded':True,
                'learning_scope':'manual_local_sql','distillation_status':followthrough_status}

    if read_only:
        try:
            with decisions._fresh_session(db) as fresh:
                row=fresh.get(AuditLog,operation_id)
                if row is None:
                    service.get_context(str(canvas_id),actor['id'])
                    return decisions._effect_unknown(operation_id,str(canvas_id))
                if row.user_id!=actor['id'] or row.tenant_id!=actor['tenant_id'] or row.action!=action:
                    return decisions._refused('Correction operation not found',http_status=404,error_code='NOT_FOUND')
                metadata=json.loads(row.metadata_json or '{}')
                if metadata.get('target_id')!=str(canvas_id):
                    return decisions._refused('Correction operation not found',http_status=404,error_code='NOT_FOUND')
                base=decisions._expected_from_metadata(metadata,operation_id=operation_id)
            result=decisions._replay(db,operation_id,base,authority=actor,target_check=check,
                success_data=data,authority_check=authority_check,resource_check=resource_check)
            return result or decisions._effect_unknown(operation_id,str(canvas_id))
        except CanvasAuthorityError as exc:
            return decisions._refused(str(exc),http_status=exc.status_code,error_code=exc.code)
        except Exception:
            return decisions._committed_unverified(operation_id,{'status':'unavailable'},target_id=str(canvas_id))
    replay=decisions._replay(db,operation_id,base,authority=actor,target_check=check,
        success_data=data,authority_check=authority_check,resource_check=resource_check)
    if replay is not None:
        return replay
    try:
        if not service.record_user_correction(str(canvas_id),actor['id'],original_action,
                corrected_action,context_info,commit=False,expected_source_audit_id=expected_source_audit_id):
            db.rollback()
            return decisions._refused('Canvas context not found',http_status=404,error_code='NOT_FOUND')
        # The existing context service must admit the clean transaction first;
        # pre-claiming here would look like unrelated caller DML and would also
        # prevent a peer winner between its source read and target claim.
        if not decisions._claim_actor(db,actor):
            db.rollback()
            return decisions._conflict('Correction authority changed',code='AUTHORITY_CHANGED')
        locator=service._prepared_correction
        extra={'locator':locator,'actor_workspace_id':actor['raw_workspace_id'],
               'actor_tenant_id':actor['raw_tenant_id'],'actor_status':actor['status'],
               'actor_role':actor['role'],'source_kind':'manual_correction'}
        if expected_source_audit_id is not None:extra['source_audit_id']=str(expected_source_audit_id)
        if locator.get('agent_id'):
            from core.canvas_correction_followthrough import reserve
            extra['followthrough']=reserve(db,actor,base,locator)
            db.flush()
        material=_correction_result_material(db,locator)
        expected={**base,'target_tenant_id':actor['tenant_id'],'target_workspace_id':actor['raw_workspace_id'],
            'agent_name':'Canvas manual correction','prior_status':'present','result_status':'corrected',
            'prior_digest':decisions._state_digest(service._context_material[locator['context_id']]),
            'result_digest':decisions._state_digest({'state':material,'decision':extra}),
            'actor_role':actor['role'],'tenant_id':actor['tenant_id'],
            'resource':'canvas_context:'+locator['context_id'],'extra':extra}
    except CanvasAuthorityError as exc:
        db.rollback()
        return decisions._refused(str(exc),http_status=exc.status_code,error_code=exc.code)
    except Exception as exc:
        db.rollback()
        logger.warning('Correction preparation refused: error_class=%s',type(exc).__name__)
        return decisions._not_applied('Correction preparation rolled back; no teaching was applied')
    try:
        result=decisions._commit_and_verify(db,expected=expected,
            audit_row=decisions._audit_row(expected=expected,actor=actor),target_check=lambda:check(expected),
            success_data=data(expected,prepared=True),authority=actor,replay_check=check,replay_data=data,
            authority_check=authority_check,resource_check=resource_check)
    except Exception:
        # The commit helper may have crossed its durability boundary before an
        # unreadable confirmation. Never label that a confirmed rollback.
        return decisions._effect_unknown(operation_id,str(canvas_id))
    if result.get('status')=='verified':
        # Preserve ordinary first-operation follow-through; never repeat it on
        # receipt replay. Its model authority/source lifecycle remains open.
        try:
            context=service.get_context(str(canvas_id),actor['id'])
            if context is not None:
                service._after_correction_commit(context,original_action,corrected_action,context_info,operation_id=operation_id)
        except Exception as exc:
            logger.debug('Separate correction follow-through unavailable: error_class=%s',type(exc).__name__)
    return result


def _attachment_physical_row(db, model, identity):
    """Physical row material for exact presence claims and private readback."""
    from sqlalchemy import select,cast,Text
    from sqlalchemy.sql.sqltypes import JSON,DateTime
    columns=[cast(c,Text).label(c.name) if isinstance(c.type,(JSON,DateTime))
             or isinstance(getattr(c.type,'impl',None),JSON) else c for c in model.__table__.columns]
    row=db.execute(select(*columns).where(model.id==str(identity))).mappings().first()
    return dict(row) if row is not None else None


def _attachment_result_material(db,locator):
    from core.models import AgentCanvasPresence,CanvasAudit
    result=_correction_result_material(db,locator)
    if result is None:
        return None
    for key,model in [('presence_id',AgentCanvasPresence),('attachment_audit_id',CanvasAudit)]:
        material=_attachment_physical_row(db,model,locator[key])
        if material is None:
            return None
        result[key]=material
    if locator.get('context_id') is None and locator.get('canvas_id'):
        result['canvas_source']=_canvas_context_source_material(db,locator['canvas_id'])
    return result


def _claim_attachment_presence(db,snapshot):
    from sqlalchemy import update,cast,Text
    from sqlalchemy.sql.sqltypes import JSON,DateTime
    from core.models import AgentCanvasPresence
    predicates=[]
    for column in AgentCanvasPresence.__table__.columns:
        value=snapshot[column.name]
        expression=(cast(column,Text) if isinstance(column.type,(JSON,DateTime))
                    or isinstance(getattr(column.type,'impl',None),JSON) else column)
        predicates.append(expression.is_(None) if value is None else expression==value)
    result=db.execute(update(AgentCanvasPresence).where(*predicates)
        .values(status=AgentCanvasPresence.status).execution_options(synchronize_session=False))
    return result.rowcount==1


def canvas_agent_attachment_audit(canvas_id,tenant_id,user_id,canvas_type,action_type,agent_id):
    """The existing attachment audit shape, shared by routes and atomic writer."""
    from core.models import CanvasAudit
    return CanvasAudit(canvas_id=canvas_id,tenant_id=tenant_id,canvas_type=canvas_type,
        action_type=action_type,user_id=user_id,agent_id=agent_id,
        details_json={'agent_id':agent_id,'source':'canvas_agent_attach'})


async def write_canvas_attachment_decision(db,*,user_id,canvas_id,agent_id=None,
                                          role='collaborator',operation_id=None,read_only=False,expected_actor_id=None,expected_role=None,detach=False,required_permission=None):
    """Atomically attach a scoped hire, context, Canvas audit and sealed receipt."""
    from types import SimpleNamespace
    from core.models import UserRole,AuditLog,AuditEventType,Canvas,AgentCanvasPresence
    from core.canvas_authority import CanvasAuthorityError
    from core.orm_transaction_ownership import caller_has_orm_writes
    from core.agent_coordination import MultiAgentCanvasService,active_canvas_agents
    from core.agent_access import scoped_agent_for_scope
    import core.agent_decision_write_service as decisions

    if not read_only and (decisions.caller_work_pending(db) or caller_has_orm_writes(db)):
        return decisions._not_applied('Finish caller-owned work before attaching a hire')
    actor=decisions._resolve_actor(db,SimpleNamespace(id=str(user_id)),minimum_role=UserRole.GUEST,
        authority_label='authenticated Canvas attachment')
    if not actor.get('ok'):
        return decisions._actor_refusal(actor)
    if required_permission is not None:
        from core.rbac_service import RBACService
        if not RBACService.check_permission(SimpleNamespace(role=actor['role']), required_permission):
            return decisions._refused('Current role lacks the required permission',
                http_status=403,error_code='PERMISSION_DENIED')
    if read_only and not str(operation_id or '').strip():
        return decisions._refused('operation_id is required',http_status=422,error_code='VALIDATION_ERROR')
    try:operation_id=decisions._operation_id('canvas-detach' if detach else 'canvas-attach',operation_id)
    except ValueError:return decisions._refused('operation_id is malformed',http_status=422,error_code='VALIDATION_ERROR')
    if expected_actor_id is not None and str(expected_actor_id)!=actor['id']:
        refused=decisions._refused('The signed-in account changed; inspect the original attachment',
            http_status=403,error_code='ACTOR_CHANGED')
        return {**refused,'operation_id':operation_id}
    def original_result(result):
        if result is not None and result.get('status')=='conflict':
            return {**result,'verification':{**result.get('verification',{}),'replay':'do_not_repeat'}}
        return result
    action='canvas_agent_detached' if detach else 'canvas_agent_attached'
    if detach:role=None
    base={'operation_id':operation_id,'schema':decisions.REVIEW_SCHEMA,'action':action,
          'event_type':AuditEventType.UPDATE.value,'target_id':str(canvas_id),'actor_id':actor['id'],
          'request_digest':decisions._request_digest(action,str(canvas_id),{'agent_id':agent_id,'role':role})}
    service=CanvasContextService(db,tenant_id=actor['tenant_id'])
    coordination=MultiAgentCanvasService(db)
    def authority_check(expected):return decisions._feedback_authority_matches(expected,actor)
    def resource_check(metadata):
        locator=(metadata.get('extra') or {}).get('locator') or {}
        if detach:
            return isinstance(locator.get('presence_id'),str) and metadata.get('resource')=='canvas_presence:'+locator['presence_id']
        return isinstance(locator.get('context_id'),str) and metadata.get('resource')=='canvas_context:'+locator['context_id']
    def check(expected):
        with decisions._fresh_session(db) as fresh:
            current=decisions._resolve_actor(fresh,SimpleNamespace(id=actor['id']),minimum_role=UserRole.GUEST,
                authority_label='authenticated Canvas attachment')
            if not current.get('ok') or not decisions._feedback_authority_matches(expected,current):
                return False
            context=CanvasContextService(fresh,tenant_id=actor['tenant_id']).get_context(str(canvas_id),actor['id'])
            locator=expected['extra']['locator']
            if detach:
                if (str(context.id) if context is not None else None)!=locator.get('context_id'):
                    return False
                if context is not None and context.agent_id!=expected['extra'].get('context_agent_id'):
                    return False
            elif context is None or str(context.id)!=locator['context_id'] or context.agent_id!=locator['agent_id']:
                return False
            material=_attachment_result_material(fresh,locator)
            return material is not None and decisions._state_digest({'state':material,'decision':expected['extra']})==expected['result_digest']
    def data(expected,prepared=False):
        extra=expected['extra'];target=extra['locator']['agent_id']
        def read(reader):
            scope=decisions._feedback_scope(actor)
            visible=active_canvas_agents(reader,str(canvas_id),scope=scope,
                                         tenant_id=expected['target_tenant_id'])
            return {'actor_id':actor['id'],'canvas_id':str(canvas_id),'agent_id':target,'requested_role':expected_role if read_only else role,'join_status':extra['join_status'],'agents':visible}
        if prepared:return read(db)
        with decisions._fresh_session(db) as fresh:return read(fresh)
    if read_only:
        try:
            with decisions._fresh_session(db) as fresh:
                row=fresh.get(AuditLog,operation_id)
                if row is None:
                    service.get_context(str(canvas_id),actor['id'])
                    return decisions._effect_unknown(operation_id,str(canvas_id))
                if row.user_id!=actor['id'] or row.tenant_id!=actor['tenant_id'] or row.action!=action:
                    return decisions._refused('Attachment operation not found',http_status=404,error_code='NOT_FOUND')
                metadata=json.loads(row.metadata_json or '{}')
                if metadata.get('target_id')!=str(canvas_id):
                    return decisions._refused('Attachment operation not found',http_status=404,error_code='NOT_FOUND')
                if expected_role is not None:
                    locator=(metadata.get('extra') or {}).get('locator') or {}
                    requested=decisions._request_digest(action,str(canvas_id),
                        {'agent_id':locator.get('agent_id'),'role':expected_role})
                    if requested!=metadata.get('request_digest'):
                        return original_result(decisions._conflict(
                            'Attachment role differs from the original operation',code='OPERATION_CONFLICT'))
                base=decisions._expected_from_metadata(metadata,operation_id=operation_id)
            return original_result(decisions._replay(db,operation_id,base,authority=actor,target_check=check,
                success_data=data,authority_check=authority_check,resource_check=resource_check)) or decisions._effect_unknown(operation_id,str(canvas_id))
        except CanvasAuthorityError as exc:
            return decisions._refused(str(exc),http_status=exc.status_code,error_code=exc.code)
        except Exception:
            return decisions._committed_unverified(operation_id,{'status':'unavailable'},target_id=str(canvas_id))
    replay=decisions._replay(db,operation_id,base,authority=actor,target_check=check,
        success_data=data,authority_check=authority_check,resource_check=resource_check)
    if replay is not None:return original_result(replay)
    try:
        # Keep the public physical-Canvas requirement; audit-only legacy sources
        # do not gain an invented presence target through context creation.
        with decisions._fresh_session(db) as fresh:
            service._read_context_authority(str(canvas_id),actor['id'])
            canvas=fresh.get(Canvas,str(canvas_id))
            if canvas is None:
                return decisions._refused('Canvas not found',http_status=404,error_code='NOT_FOUND')
            canvas_type,canvas_tenant=canvas.canvas_type,canvas.tenant_id
        if detach:
            context=service.get_context(str(canvas_id),actor['id'])
            service._guard_context_write(str(canvas_id),actor['id'],context,agent_id=str(agent_id))
        else:
            context=service.bind_context(str(canvas_id),canvas_type or 'generic',actor['id'],agent_id=str(agent_id),commit=False)
        prior_material=service._context_material.get(str(context.id),{'context':'absent'}) if context is not None else {'context':'absent'}
        admitted_source=service._context_authority[(str(canvas_id),actor['id'])]['source_material']['canvas']
        if admitted_source is None:
            raise CanvasAuthorityError('Canvas not found',status_code=404,code='NOT_FOUND')
        canvas_type,canvas_tenant=admitted_source['canvas_type'],admitted_source['tenant_id']
        if not decisions._claim_actor(db,actor):
            db.rollback()
            return decisions._conflict('Attachment authority changed',code='AUTHORITY_CHANGED')
        if not detach:
            joined=await coordination.add_agent_to_canvas(str(agent_id),str(canvas_id),str(canvas_tenant),role,commit=False)
        presences=db.query(AgentCanvasPresence).filter(AgentCanvasPresence.agent_id==str(agent_id),
            AgentCanvasPresence.canvas_id==str(canvas_id),AgentCanvasPresence.tenant_id==str(canvas_tenant),
            AgentCanvasPresence.status=='active').all()
        if detach and not presences:
            db.rollback()
            return decisions._refused('Attached agent not found',http_status=404,error_code='NOT_FOUND')
        if len(presences)!=1:
            db.rollback()
            return decisions._conflict('Attachment presence is ambiguous',code='PRESENCE_AMBIGUOUS')
        presence=presences[0]
        if not _claim_attachment_presence(db,_attachment_physical_row(db,AgentCanvasPresence,presence.id)):
            db.rollback()
            return decisions._conflict('Attachment presence changed',code='STALE_PRESENCE')
        if detach:
            joined=await coordination.remove_agent_from_canvas(str(agent_id),str(canvas_id),str(canvas_tenant),commit=False)
            if joined['status']!='removed':
                db.rollback()
                return decisions._conflict('Presence changed before detach',code='STALE_PRESENCE')
            if context is not None and context.agent_id==str(agent_id):
                context.agent_id=None
                context.last_activity_at=datetime.now(timezone.utc)
        audit=canvas_agent_attachment_audit(str(canvas_id),str(canvas_tenant),actor['id'],canvas_type,
            'agent_detached' if detach else 'agent_attached',str(agent_id))
        audit.created_at=datetime.now(timezone.utc)
        db.add(audit);db.flush()
        locator={'context_id':str(context.id) if context is not None else None,'agent_id':str(agent_id),'presence_id':str(presence.id),
                 'attachment_audit_id':str(audit.id)}
        extra={'locator':locator,'join_status':joined['status'],'presence_role':presence.role,
               'actor_workspace_id':actor['raw_workspace_id'],'actor_tenant_id':actor['raw_tenant_id'],
               'actor_status':actor['status'],'actor_role':actor['role']}
        if detach:
            locator['canvas_id']=str(canvas_id)
            extra['context_agent_id']=context.agent_id if context is not None else None
        material=_attachment_result_material(db,locator)
        expected={**base,'target_tenant_id':str(canvas_tenant),'target_workspace_id':admitted_source['workspace_id'],
                  'agent_name':'Canvas hire decision','prior_status':'present','result_status':'detached' if detach else 'attached',
                  'prior_digest':decisions._state_digest(prior_material),
                  'result_digest':decisions._state_digest({'state':material,'decision':extra}),
                  'actor_role':actor['role'],'tenant_id':actor['tenant_id'],
                  'resource':('canvas_presence:'+str(presence.id) if detach else 'canvas_context:'+str(context.id)),'extra':extra}
        success=data(expected,prepared=True)
    except CanvasAuthorityError as exc:
        if exc.code!='CALLER_TRANSACTION_OWNED':db.rollback()
        return decisions._refused(str(exc),http_status=exc.status_code,error_code=exc.code)
    except Exception as exc:
        db.rollback();logger.warning('Canvas attachment preparation refused: error_class=%s',type(exc).__name__)
        return decisions._not_applied('Attachment preparation rolled back; no hire was attached')
    try:
        result=decisions._commit_and_verify(db,expected=expected,
            audit_row=decisions._audit_row(expected=expected,actor=actor),target_check=lambda:check(expected),
            success_data=success,authority=actor,replay_check=check,replay_data=data,
            authority_check=authority_check,resource_check=resource_check)
    except Exception:return decisions._effect_unknown(operation_id,str(canvas_id))
    result=original_result(result)
    if detach and result.get('status')=='verified':
        try:await coordination.broadcast_agent_leave_from_canvas(str(agent_id),str(canvas_id),str(canvas_tenant))
        except Exception as exc:logger.debug('Committed detach notification unavailable: error_class=%s',type(exc).__name__)
    if result.get('status')=='verified' and joined['status']=='joined':
        try:await coordination.broadcast_agent_join_to_canvas(str(agent_id),str(canvas_id),str(canvas_tenant),presence.role)
        except Exception as exc:logger.debug('Committed attachment notification unavailable: error_class=%s',type(exc).__name__)
    return result



def read_canvas_attached_agents(db,*,user_id,canvas_id,required_permission=None):
    """Current-principal public hire list over the existing Canvas/Agent policies."""
    from types import SimpleNamespace
    from core.models import UserRole
    from core.canvas_authority import CanvasAuthorityError
    from core.agent_coordination import active_canvas_agents
    import core.agent_decision_write_service as decisions
    actor=decisions._resolve_actor(db,SimpleNamespace(id=str(user_id)),minimum_role=UserRole.GUEST,
        authority_label='authenticated Canvas hire read')
    if not actor.get('ok'):return decisions._actor_refusal(actor)
    if required_permission is not None:
        from core.rbac_service import RBACService
        if not RBACService.check_permission(SimpleNamespace(role=actor['role']), required_permission):
            return decisions._refused('Current role lacks the required permission',
                http_status=403,error_code='PERMISSION_DENIED')
    try:
        with decisions._fresh_session(db) as fresh:
            service=CanvasContextService(fresh,tenant_id=actor['tenant_id'])
            authority=service._read_context_authority(str(canvas_id),actor['id'])
            source=authority['source_material']
            if source['canvas'] is None:
                return decisions._refused('Canvas not found',http_status=404,error_code='NOT_FOUND')
            agents=active_canvas_agents(fresh,str(canvas_id),scope=decisions._feedback_scope(actor),
                                       tenant_id=source['canvas']['tenant_id'])
            current=decisions._resolve_actor(fresh,SimpleNamespace(id=actor['id']),minimum_role=UserRole.GUEST,
                authority_label='authenticated Canvas hire read')
            fields=('id','status','role','raw_tenant_id','raw_workspace_id')
            if not current.get('ok') or any(actor.get(key)!=current.get(key) for key in fields):
                return decisions._refused('Canvas viewer changed; refresh your account',http_status=403,error_code='AUTHORITY_CHANGED')
            if _canvas_context_source_material(fresh,str(canvas_id))!=source:
                return decisions._conflict('Canvas source changed during read',code='STALE_SOURCE')
            return {'status':'verified','data':{'canvas_id':str(canvas_id),'agents':agents}}
    except CanvasAuthorityError as exc:
        return decisions._refused(str(exc),http_status=exc.status_code,error_code=exc.code)
    except Exception as exc:
        logger.warning('Canvas hire read unavailable: error_class=%s',type(exc).__name__)
        return decisions._refused('Canvas hire state unavailable',http_status=503,error_code='READBACK_UNAVAILABLE')


def canvas_context_turn_operation(kind, user_id, canvas_id, turn_id):
    """Scope an existing turn key without exposing it or using a session key."""
    if turn_id is None or not str(turn_id):
        return None
    import hashlib
    encoded = json.dumps([str(kind), str(user_id), str(canvas_id), str(turn_id)],
                         separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return "canvas-" + str(kind) + "-turn:" + hashlib.sha256(encoded).hexdigest()


def _context_operation_material(db, locator):
    material = _correction_result_material(db, locator)
    if material is None:
        return None
    context = material.get("context_id") or {}
    agent_id = context.get("agent_id")
    material["agent_authority"] = None
    if agent_id:
        from core.models import AgentRegistry
        agent = db.get(AgentRegistry, str(agent_id))
        if agent is None:
            return None
        material["agent_authority"] = {name: getattr(agent, name) for name in
            ("id", "tenant_id", "workspace_id", "status", "user_id")}
    if locator.get("session_id") is not None:
        from core.models import ChatSession
        session = _attachment_physical_row(db, ChatSession, locator["session_id"])
        if session is None:
            return None
        material["bound_session"] = session
    return material


def write_canvas_context_decision(db, *, user_id, canvas_id, kind, payload=None,
                                  operation_id=None, read_only=False):
    """Seal one context operation using the shared decision transaction frame."""
    from types import SimpleNamespace
    from core.models import UserRole, AuditLog, AuditEventType
    from core.canvas_authority import CanvasAuthorityError
    from core.orm_transaction_ownership import caller_has_orm_writes
    import core.agent_decision_write_service as decisions
    actions = {"state": "canvas_context_state_updated", "history": "canvas_context_history_added",
               "reset": "canvas_context_reset", "ensure": "canvas_context_initialized",
               "bind": "canvas_context_chat_bound", "create": "canvas_context_created"}
    if kind not in actions:
        return decisions._refused("Unknown context operation", http_status=422, error_code="VALIDATION_ERROR")
    if not read_only and (decisions.caller_work_pending(db) or caller_has_orm_writes(db)):
        return decisions._not_applied("Finish caller-owned work before updating context")
    actor = decisions._resolve_actor(db, SimpleNamespace(id=str(user_id)),
        minimum_role=UserRole.GUEST, authority_label="authenticated Canvas context")
    if not actor.get("ok"):
        return decisions._actor_refusal(actor)
    if read_only and not str(operation_id or "").strip():
        return decisions._refused("operation_id is required", http_status=422, error_code="VALIDATION_ERROR")
    try:
        operation_id = decisions._operation_id("canvas-context", operation_id)
    except ValueError:
        return decisions._refused("operation_id is malformed", http_status=422, error_code="VALIDATION_ERROR")
    action = actions[kind]
    base = {"operation_id": operation_id, "schema": decisions.REVIEW_SCHEMA, "action": action,
            "event_type": AuditEventType.UPDATE.value, "target_id": str(canvas_id),
            "actor_id": actor["id"], "request_digest": decisions._request_digest(action, str(canvas_id), payload)}
    service = CanvasContextService(db, tenant_id=actor["tenant_id"])
    def authority(expected):
        return (decisions._feedback_authority_matches(expected, actor)
                and expected["extra"].get("actor_role") == actor["role"])
    def resource(expected):
        locator = expected.get("extra", {}).get("locator", {})
        return isinstance(locator.get("context_id"), str) and expected.get("resource") == "canvas_context:" + locator["context_id"]
    def check(expected):
        with decisions._fresh_session(db) as fresh:
            live = CanvasContextService(fresh, tenant_id=actor["tenant_id"])
            context = live.get_context(str(canvas_id), actor["id"])
            locator = expected["extra"]["locator"]
            if context is None or str(context.id) != locator["context_id"]:
                return False
            current = decisions._resolve_actor(fresh, SimpleNamespace(id=actor["id"]),
                minimum_role=UserRole.GUEST, authority_label="original context readback")
            if not current.get("ok") or not decisions._feedback_authority_matches(expected, current):
                return False
            if locator.get("session_id") is not None:
                from core.chat_message_authority import resolve_chat_read_scope
                admitted = resolve_chat_read_scope(fresh, locator["session_id"], SimpleNamespace(id=actor["id"]))
                if not admitted.get("ok") or not admitted.get("durable_session") or admitted.get("needs_reclaim"):
                    return False
            material = _context_operation_material(fresh, locator)
            return material is not None and decisions._state_digest(
                {"state": material, "decision": expected["extra"]}) == expected["result_digest"]
    def data(expected):
        return {"canvas_id": str(canvas_id), "context_id": expected["extra"]["locator"]["context_id"]}
    if read_only:
        try:
            with decisions._fresh_session(db) as fresh:
                row = fresh.get(AuditLog, operation_id)
                if row is None:
                    service.get_context(str(canvas_id), actor["id"])
                    return decisions._effect_unknown(operation_id, str(canvas_id))
                if row.user_id != actor["id"] or row.tenant_id != actor["tenant_id"] or row.action != action:
                    return decisions._refused("Context operation not found", http_status=404, error_code="NOT_FOUND")
                metadata = json.loads(row.metadata_json or "{}")
                if metadata.get("target_id") != str(canvas_id):
                    return decisions._refused("Context operation not found", http_status=404, error_code="NOT_FOUND")
                base = decisions._expected_from_metadata(metadata, operation_id=operation_id)
            return decisions._replay(db, operation_id, base, authority=actor, target_check=check,
                success_data=data, authority_check=authority, resource_check=resource) or decisions._effect_unknown(operation_id, str(canvas_id))
        except CanvasAuthorityError as exc:
            return decisions._refused(str(exc), http_status=exc.status_code, error_code=exc.code)
        except Exception:
            return decisions._committed_unverified(operation_id, {"status": "unavailable"}, target_id=str(canvas_id))
    replay = decisions._replay(db, operation_id, base, authority=actor, target_check=check,
        success_data=data, authority_check=authority, resource_check=resource)
    if replay is not None:
        return replay
    try:
        if kind == "bind":
            context = service.bind_context(str(canvas_id), payload["canvas_type"], actor["id"],
                agent_id=payload.get("agent_id"), session_id=payload.get("session_id"), commit=False)
            prior = service._context_material.get(str(context.id))
        else:
            context = service.get_context(str(canvas_id), actor["id"])
            prior = service._context_material.get(str(context.id)) if context is not None else None
            if context is None:
                if kind not in ("ensure", "create"):
                    return decisions._refused("Canvas context not found", http_status=404, error_code="NOT_FOUND")
                context = service._create_context_from_snapshot(str(canvas_id), payload["canvas_type"], actor["id"],
                    agent_id=payload.get("agent_id"), initial_state=payload.get("initial_state"), commit=False)
            else:
                if kind == "create":
                    return decisions._conflict("Context already exists", code="STALE_CONTEXT")
                service._guard_context_write(str(canvas_id), actor["id"], context)
                if kind == "state":
                    context.current_state = {**(context.current_state or {}), **payload}
                elif kind == "history":
                    context.session_history = [*(context.session_history or []),
                        {**payload, "timestamp": datetime.now(timezone.utc).isoformat()}]
                elif kind == "reset":
                    context.current_state = {}; context.session_history = []
                    context.user_corrections = []; context.user_preferences = {}
                elif payload.get("initial_state"):
                    context.current_state = {**(context.current_state or {}), **payload["initial_state"]}
                if kind != "ensure" or payload.get("initial_state"):
                    context.last_activity_at = datetime.now(timezone.utc)
        if not decisions._claim_actor(db, actor):
            db.rollback()
            return decisions._conflict("Context authority changed", code="AUTHORITY_CHANGED")
        db.flush()
        locator = {"context_id": str(context.id)}
        if kind == "bind" and payload.get("session_id") is not None:
            locator["session_id"] = str(payload["session_id"])
        extra = {"locator": locator, "actor_workspace_id": actor["raw_workspace_id"],
                 "actor_tenant_id": actor["raw_tenant_id"], "actor_status": actor["status"],
                 "actor_role": actor["role"], "context_operation": kind}
        expected = {**base, "target_tenant_id": actor["tenant_id"], "target_workspace_id": actor["raw_workspace_id"],
            "agent_name": "Canvas context", "prior_status": "present" if prior else "absent", "result_status": kind,
            "prior_digest": decisions._state_digest(prior),
            "result_digest": decisions._state_digest({"state": _context_operation_material(db, locator), "decision": extra}),
            "actor_role": actor["role"], "tenant_id": actor["tenant_id"],
            "resource": "canvas_context:" + str(context.id), "extra": extra}
    except CanvasAuthorityError as exc:
        db.rollback()
        return decisions._refused(str(exc), http_status=exc.status_code, error_code=exc.code)
    except Exception as exc:
        db.rollback()
        logger.warning("Context preparation refused: error_class=%s", type(exc).__name__)
        return decisions._not_applied("Context preparation rolled back")
    try:
        return decisions._commit_and_verify(db, expected=expected,
            audit_row=decisions._audit_row(expected=expected, actor=actor), target_check=lambda: check(expected),
            success_data=data(expected), authority=actor, replay_check=check, replay_data=data,
            authority_check=authority, resource_check=resource)
    except Exception:
        return decisions._effect_unknown(operation_id, str(canvas_id))
