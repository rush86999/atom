"""
Student agent learning.

Two complementary pathways, by design:
- TEACHER: the Atom meta agent teaches a student directly (a lesson, a
  correction, a worked example). This is the fast path — it only speeds
  up learning; it is not the only pathway.
- OBSERVATION: a student learns on its own by watching the workspace —
  human HITL approvals, workflow executions, and peer agent runs relevant
  to its capabilities. Slower, but always available.

Both pathways append to the student's learning log and nudge its
confidence upward in small, capped steps. Neither pathway can promote a
student on its own: the nudge ceiling sits below the promotion threshold
so maturity transitions still go through the training/graduation system
(StudentTrainingService.complete_training_session, graduation exams).

Work-time application: the log is not write-only. get_agent_lessons +
format_lessons_block put permanent lessons (teacher lessons, observed
human corrections) back in front of the agent in every chat turn, canvas
edit plan, and task execution — the point of teaching.
"""

import json
import logging
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.models import AgentRegistry, AgentStatus, AuditLog, DatasetEntry

logger = logging.getLogger(__name__)

# Promotion to INTERN happens at confidence >= 0.5 via the training system.
# Learning nudges stop here so no amount of teaching or observation can
# graduate a student by itself.
_CONFIDENCE_CEILING = 0.45

_TEACHER_BOOST = 0.05   # a curated lesson from the meta agent
_OBSERVATION_BOOST = 0.01  # witnessing one relevant event

MAX_LOG_ENTRIES = 200

# ---------------------------------------------------------------------------
# Work-time lesson application
# ---------------------------------------------------------------------------
# Lessons are PERMANENT training, not just confidence signals: a lesson taught
# once via /teach (or a human correction observed on the job) must shape every
# later chat turn, canvas edit, and task execution — including after the agent
# graduates beyond STUDENT. Storage alone changes a score; these accessors are
# what put the lesson in front of the model at work time.
WORK_TIME_LESSON_LIMIT = 5
# A governing lesson can carry a trailing exception ("...unless the account
# is on hold") that changes its meaning. Do not cut that clause off at 320
# chars; the block still stays bounded at five lessons.
_LESSON_TEXT_CHARS = 2000
_LESSON_BLOCK_CHARS = 8000

# A lesson taught from a canvas (TrainingPanel on /canvas/{id}) carries the
# canvas it was taught on — name, app, and a bounded content digest — so at
# retrieval the agent knows WHAT the lesson is about, not just the rule.
_CANVAS_DIGEST_CHARS = 400

# Log entries that carry standing guidance (vs. one-time event observations).
_PERMANENT_OBSERVATIONS = {"human_correction", "user_style"}


def _new_entry_id() -> str:
    """Stable per-entry handle, minted at write time so the canvas Training
    tab can address ONE teaching point for editing/deletion (the log itself
    is append-only JSON, not a keyed table)."""
    return uuid.uuid4().hex


def _is_permanent_lesson(entry: Dict[str, Any]) -> bool:
    """Teacher lessons and observed human corrections are standing guidance;
    plain event observations (an approval happened, a workflow ran) are not."""
    if not isinstance(entry, dict):
        return False
    if entry.get("source") == "teacher":
        return True
    return (
        entry.get("source") == "observation"
        and entry.get("observation_type") in _PERMANENT_OBSERVATIONS
    )


def _lesson_text(entry: Dict[str, Any]) -> str:
    return str(entry.get("lesson") or entry.get("summary") or "").strip()


def _artifact_lesson_fields(
    applies_to: Optional[Sequence[str]] = None,
    format_spec: Optional[Dict[str, Any]] = None,
    conditions: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Validate optional artifact teaching without creating a second store."""
    if not format_spec and not applies_to and not context:
        return {}
    from core.artifact_teaching import (
        normalize_artifact_teaching,
        normalize_lesson_context,
    )

    if not format_spec and not applies_to:
        # Context-only lessons (conversation learning) do not declare an
        # artifact format; do not manufacture a "format_spec is required"
        # error for them.
        lesson_context = normalize_lesson_context(context or {})
        return {"revision": 1, "context": lesson_context} if lesson_context else {}

    normalized = normalize_artifact_teaching(
        applies_to, format_spec or {}, conditions or {})
    fields: Dict[str, Any] = {
        "applies_to": normalized["applies_to"],
        "conditions": normalized["conditions"],
        "revision": 1,
    }
    lesson_context = normalize_lesson_context(context or {})
    if lesson_context:
        fields["context"] = lesson_context
    if normalized["format_spec"]:
        fields["format_spec"] = normalized["format_spec"]
    if normalized["unsupported"]:
        fields["unsupported_format_keys"] = normalized["unsupported"]
    if normalized["errors"]:
        fields["format_errors"] = normalized["errors"]
    return fields


def _canvas_digest(content: Any) -> str:
    """Bounded plain-text digest of canvas content at teach time. The digest
    is recall context ("what the canvas looked like when I was taught this"),
    not an editable artifact — so lossy flattening is fine."""
    parts: List[str] = []
    if isinstance(content, str):
        parts.append(re.sub(r"<[^>]+>", " ", content))
    elif isinstance(content, dict):
        for value in content.values():
            if isinstance(value, str):
                parts.append(re.sub(r"<[^>]+>", " ", value))
            elif value is not None:
                parts.append(json.dumps(value, default=str, ensure_ascii=False))
    elif content is not None:
        parts.append(json.dumps(content, default=str, ensure_ascii=False))
    text = " ".join(p.strip() for p in parts if p and p.strip())
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > _CANVAS_DIGEST_CHARS:
        text = text[:_CANVAS_DIGEST_CHARS] + "…"
    return text


def build_canvas_context(db: Session, canvas_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """Snapshot the named canvas (name, app, bounded content digest) for a
    lesson entry — what the teacher was looking at when they taught it.
    Fault-isolated: returns None when the canvas is missing or anything
    fails; a teach must never break on context capture."""
    if not canvas_id:
        return None
    try:
        from core.canvas_app_schema import normalize_app_type, resolve_app_spec
        from core.models import Canvas

        canvas = db.query(Canvas).filter(Canvas.id == canvas_id).first()
        if canvas is None:
            return None
        # File binding wins over the legacy registry canvas_type so an office
        # .xlsx canvas reports "office_excel" instead of the generic "sheet".
        spec = resolve_app_spec(canvas.canvas_type, canvas.content)
        canvas_type = spec.canvas_type or normalize_app_type(canvas.canvas_type)
        return {
            "canvas_id": str(canvas.id),
            "name": str(canvas.name or "")[:120],
            "canvas_type": canvas_type,
            "label": spec.label,
            "digest": _canvas_digest(canvas.content),
        }
    except Exception as e:
        logger.debug(f"canvas context capture skipped for {canvas_id}: {e}")
        return None


def get_agent_lessons(
    db: Session,
    agent_id: str,
    query: Optional[str] = None,
    limit: int = WORK_TIME_LESSON_LIMIT,
    goal_id: Optional[str] = None,
    include_workspace: bool = True,
    *,
    task_context: Optional[Dict[str, Any]] = None,
    workspace_id: Optional[str] = None,
    include_context_bound: bool = False,
) -> List[Dict[str, Any]]:
    """The agent's permanent lessons, newest first, for injection at work time.

    Reads the durable learning log from AgentRegistry.configuration — the
    same store learn_from_teacher / learn_from_observation write. Works for
    ANY agent status: lessons survive graduation (that is what makes a
    trained agent stay trained). When ``query`` is given, lessons are
    keyword-scored against it and relevance breaks recency ties, so the
    lessons that matter for THIS task fit in the limit. Fault-isolated:
    returns [] on any failure — never blocks the working turn.

    ``goal_id`` is the SCOPE the caller is working in. A lesson can be taught
    against one goal ("check the FX rate before asking me" — true for that
    deal, noise everywhere else) or for all of the agent's work. Pass the
    goal being worked and goal-scoped lessons for THAT goal are included;
    omit it (chat, canvas edits, ordinary task runs) and only the agent's
    global lessons apply. Entries written before scope existed have none and
    are therefore global — the historical behaviour, unchanged.
    """
    lessons = [
        e for e in _current_reference_lessons(db, _permanent_lessons(db, agent_id))
        if _lesson_in_scope(e, goal_id)
    ]
    # SIBLING LESSONS. Teaching is addressed to "the agent I am talking to", but
    # the knowledge usually is not: a pricing rule taught to the Sales Agent is
    # equally true for the Chat Assistant, and the operator has no way to know
    # which agent a given chat turn is routed to. Retrieval was strictly
    # per-agent, so the same rule surfaced or vanished depending on the routing
    # (live 2026-09-16: "depreciate a used machine's price from the new list
    # price" was taught and stored, then the very next turn answered as if it had
    # never been said). Lessons taught to THIS agent keep priority; relevant ones
    # from sibling agents in the same workspace fill the remaining slots, tagged
    # with their source so the model can attribute them.
    if include_workspace and query:
        # COLLECT ALL candidates, then rank, then cap. Capping here (the first cut)
        # kept the newest `limit` siblings and dropped the highest-SCORING ones,
        # so a 5-token match on "list price for a used machine" was discarded in
        # favour of four unrelated recent lessons — the pool is small and local,
        # so there is no reason to truncate before scoring.
        _own = {id(e) for e in lessons}
        for entry in _workspace_lessons(db, agent_id):
            if id(entry) in _own:
                continue
            if _lesson_in_scope(entry, goal_id):
                lessons.append(entry)

    if not include_context_bound:
        from core.artifact_teaching import evaluate_lesson_context

        applicable: List[Dict[str, Any]] = []
        for entry in lessons:
            lesson_context = entry.get("context") or {}
            if not lesson_context:
                applicable.append(entry)
                continue
            if task_context is None:
                # A context-bound lesson cannot be safely generalized when
                # the caller has not established the task context.
                continue
            evaluation = evaluate_lesson_context(
                lesson_context,
                task_context,
                workspace_id=workspace_id or entry.get("workspace_id"),
            )
            if evaluation.get("status") == "applicable":
                applicable.append(entry)
        lessons = applicable

    if query:
        q_tokens = {
            t for t in re.findall(r"[a-z0-9]{3,}", str(query).lower())
            if t not in {"the", "and", "for", "with", "this", "that", "please", "can", "you", "your"}
        }
        def _score(entry: Dict[str, Any]) -> int:
            # The canvas a lesson was taught on is part of the lesson's
            # subject: "the invoice sheet" should surface the lesson taught
            # on that canvas even if the rule text never says "invoice".
            canvas = entry.get("canvas") if isinstance(entry.get("canvas"), dict) else {}
            haystack = " ".join((
                str(entry.get("topic") or ""),
                _lesson_text(entry),
                str(canvas.get("name") or ""),
                str(canvas.get("label") or ""),
                str(canvas.get("digest") or ""),
            )).lower()
            return sum(1 for t in q_tokens if t in haystack)

        # Relevance first, then OWN lessons ahead of sibling ones, then recency
        # (the list is newest-first and sort is stable, so equal keys keep it).
        # A sibling rule must never displace the agent's own guidance on a tie.
        lessons.sort(
            key=lambda e: (_score(e), 0 if not e.get("_source_agent_id") else 1),
            reverse=True,
        )

    return lessons[:max(0, limit)]


def _workspace_peers(db: Session, agent_id: str) -> List[str]:
    """Other agent ids whose lessons may apply to this agent's work.

    Workspace-scoped, with one deliberate exception: agents whose
    ``workspace_id`` is unset are treated as compatible with every workspace.
    In this single-tenant app most shipped agents carry no workspace at all
    (only the chat agent did), so requiring an exact match would exclude exactly
    the agents the operator teaches from the ones they talk to — which is the
    failure this exists to fix. Fault-isolated → []."""
    try:
        import os as _os

        me = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).first()
        my_ws = str(getattr(me, "workspace_id", None) or "") if me else ""
        legacy_cross_workspace = _os.getenv(
            "ATOM_LEGACY_CROSS_WORKSPACE_TEACHING", "0"
        ).lower() in {"1", "true", "on", "yes"}
        peers: List[str] = []
        for other in db.query(AgentRegistry).all():
            oid = str(getattr(other, "id", "") or "")
            if not oid or oid == str(agent_id):
                continue
            o_ws = str(getattr(other, "workspace_id", None) or "")
            if my_ws and o_ws and o_ws == my_ws:
                peers.append(oid)
            elif legacy_cross_workspace and (not o_ws or not my_ws):
                # Explicit legacy opt-in only. A missing workspace is NOT
                # permission to share governing teaching across workspaces.
                peers.append(oid)
        return peers
    except Exception as e:  # noqa: BLE001 — sibling recall is additive
        logger.debug(f"workspace lesson peers unavailable: {e}")
        return []


def _workspace_lessons(db: Session, agent_id: str) -> List[Dict[str, Any]]:
    """Permanent lessons from sibling agents, newest first, source-tagged."""
    out: List[Dict[str, Any]] = []
    for peer_id in _workspace_peers(db, agent_id):
        for entry in _current_reference_lessons(db, _permanent_lessons(db, peer_id)):
            tagged = dict(entry)
            tagged["_source_agent_id"] = peer_id
            out.append(tagged)
    return out


def _current_reference_lessons(
    db: Session, lessons: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Apply the same source checks before own or sibling lessons are ranked.

    Check each agent's journal separately: copied lesson ids on another agent
    must not make an unrelated current lesson stale. The raw journal remains
    intact for review; this filter controls work-time consumption only.
    """
    stale_ids = (_reference_bound_stale_ids(db, lessons)
                 | _native_source_stale_ids(db, lessons)
                 | _screened_email_stale_ids(db, lessons)
                 | _email_source_binding_stale_ids(db, lessons))
    return [entry for entry in lessons
            if not _lesson_revalidation_required(entry)
            and str(entry.get("id") or "") not in stale_ids]


def _native_source_stale_ids(
    db: Session, lessons: Sequence[Dict[str, Any]]
) -> set:
    """Withhold obsolete native guidance without requiring a panel read."""
    stale = set()
    checked = {}
    for entry in lessons:
        details = entry.get("details")
        learning = details.get("conversation_learning") if isinstance(details, dict) else None
        if not isinstance(learning, dict) or learning.get("source_kind") != "native_chat":
            continue
        key = tuple(str(learning.get(field) or "") for field in (
            "source_owner_id", "thread_id", "workspace_id", "tenant_id", "source_revision"))
        if key not in checked:
            try:
                from core.conversation_learning import native_chat_source_is_current

                checked[key] = native_chat_source_is_current(
                    db, owner_id=key[0], thread_id=key[1], workspace_id=key[2],
                    tenant_id=key[3], source_revision=key[4])
            except Exception as exc:  # unavailable source cannot certify guidance
                logger.debug("Native teaching source unavailable (%s)", type(exc).__name__)
                checked[key] = False
        if not checked[key]:
            stale.add(str(entry.get("id") or ""))
    return stale


def _screened_email_stale_ids(
    db: Session, lessons: Sequence[Dict[str, Any]],
) -> set:
    """Withhold screened email guidance when its bound statement is stale."""
    from core.conversation_learning import screened_email_statement_is_current

    stale = set()
    checked = {}
    for entry in lessons:
        details = entry.get("details")
        learning = details.get("conversation_learning") if isinstance(details, dict) else None
        if not isinstance(learning, dict) or "screened_email_statement" not in learning:
            continue
        statement = learning.get("screened_email_statement")
        statement = statement if isinstance(statement, dict) else {}
        scope = tuple(str(learning.get(field) or "") for field in (
            "source_owner_id", "thread_id", "workspace_id", "tenant_id"))
        version = tuple(str(statement.get(field) or "") for field in (
            "message_id", "revision", "authored_sha256"))
        key = scope + version
        if key not in checked:
            try:
                checked[key] = screened_email_statement_is_current(
                    db, owner_id=key[0], thread_id=key[1], workspace_id=key[2],
                    tenant_id=key[3], message_id=key[4], revision=key[5],
                    authored_sha256=key[6])
            except Exception as exc:
                logger.debug("Screened email source unavailable (%s)", type(exc).__name__)
                checked[key] = False
        if not checked[key]:
            stale.add(str(entry.get("id") or ""))
    return stale


def _email_source_binding_stale_ids(
    db: Session, lessons: Sequence[Dict[str, Any]],
) -> set:
    """Withhold email-bound guidance when its authorized thread changed."""
    from core.conversation_learning import email_source_binding_is_current

    stale = set()
    checked = {}
    for entry in lessons:
        details = entry.get("details")
        learning = details.get("conversation_learning") if isinstance(details, dict) else None
        if not isinstance(learning, dict) or "email_source_binding" not in learning:
            continue
        binding = learning.get("email_source_binding")
        if not isinstance(binding, dict) or not binding:
            # Explicit marker with no valid content cannot certify reuse.
            stale.add(str(entry.get("id") or ""))
            continue
        scope = tuple(str(learning.get(field) or "") for field in (
            "source_owner_id", "thread_id", "workspace_id", "tenant_id"))
        try:
            version = json.dumps(binding, sort_keys=True, default=str)
        except (TypeError, ValueError):
            version = repr(binding)
        key = scope + (version,)
        if key not in checked:
            try:
                checked[key] = email_source_binding_is_current(
                    db, owner_id=key[0], thread_id=key[1], workspace_id=key[2],
                    tenant_id=key[3], binding=binding)
            except Exception as exc:
                logger.debug("Email source binding unavailable (%s)", type(exc).__name__)
                checked[key] = False
        if not checked[key]:
            stale.add(str(entry.get("id") or ""))
    return stale


def _permanent_lessons(db: Session, agent_id: str) -> List[Dict[str, Any]]:
    """EVERY permanent lesson for the agent, newest first, ignoring scope.

    The raw journal view: dedup ("is this rule already known at least as
    broadly?") and the goal-run page's "what has it learned" list need to see
    goal-scoped entries too, which ``get_agent_lessons`` deliberately hides
    from work time. Fault-isolated → []."""
    try:
        agent = db.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id
        ).first()
    except Exception as e:
        logger.debug(f"lesson lookup failed for {agent_id}: {e}")
        return []
    if agent is None:
        return []
    config = agent.configuration if isinstance(agent.configuration, dict) else {}
    learning = config.get("learning")
    log = learning.get("log") if isinstance(learning, dict) else None
    if not isinstance(log, list):
        return []

    lessons = [e for e in log if _is_permanent_lesson(e)]
    lessons.reverse()  # newest first (the log is append-ordered)
    return lessons


def _lesson_revalidation_required(entry: Dict[str, Any]) -> bool:
    """True when a reference-bound lesson's governing resource changed.

    The entry stays in the raw journal with its provenance; work-time
    injection skips it until the candidate is reviewed again.
    """
    details = entry.get("details") if isinstance(entry.get("details"),
                                                dict) else {}
    learning = details.get("conversation_learning") if isinstance(
        details.get("conversation_learning"), dict) else {}
    return bool(learning.get("revalidation_required"))


def _reviewed_dataset_scope(db, entry, learning):
    """Read frozen scope, including the original promotion journal schema.

    Legacy journals omitted scope copies. Their exact saved promotion owns
    that scope; a current dataset or reader never supplies it instead.
    """
    copied = (learning.get("workspace_id"), learning.get("tenant_id"))
    if ("workspace_id" in learning and "tenant_id" in learning
            and all(isinstance(value, str) for value in copied)):
        return copied
    try:
        from core.conversation_learning import load_candidate, SOURCE_KIND_EMAIL
        # Never infer a historical scope from the current dataset or reader.
        thread_id = learning.get("thread_id")
        candidate_id = learning.get("candidate_id")
        agent_id = learning.get("agent_id")
        digest = learning.get("digest")
        if not all(isinstance(value, str) and value for value in
                   (thread_id, candidate_id, agent_id, digest)):
            return None
        with db.no_autoflush:
            candidate = load_candidate(
                db, thread_id, candidate_id,
                source_kind=learning.get("source_kind") or SOURCE_KIND_EMAIL)
        if candidate is None:
            return None
        if (candidate.agent_id != agent_id
                or candidate.thread_id != thread_id
                or candidate.candidate_id != candidate_id
                or candidate.digest != digest
                or candidate.revision != learning.get("revision")
                or candidate.promoted_entry_id != str(entry.get("id") or "")):
            return None
        scope = (candidate.workspace_id, candidate.tenant_id)
        if not all(isinstance(value, str) for value in scope):
            return None
        for key, value in zip(("workspace_id", "tenant_id"), scope):
            if key in learning and learning[key] != value:
                return None
        return scope
    except Exception as exc:
        logger.debug("Legacy reference scope unavailable (%s)", type(exc).__name__)
        return None


def _reference_bound_stale_ids(
    db: Session, lessons: Sequence[Dict[str, Any]]
) -> set:
    """Require current dataset material in its frozen review scope.

    Use the same scope predicate as the source collector. Group queries by
    the journal's reviewed scope so a matching resource in one scope cannot
    certify another lesson's binding. Unrecoverable scope cannot certify reuse;
    unbound ordinary guidance is unaffected. No journal writes are made.
    """
    grouped: Dict[Tuple[str, str], set] = {}
    bindings = []
    bound_ids: set = set()
    for entry in lessons:
        details = entry.get("details") if isinstance(entry.get("details"),
                                                    dict) else {}
        learning = details.get("conversation_learning") if isinstance(
            details.get("conversation_learning"), dict) else {}
        scope = _reviewed_dataset_scope(db, entry, learning)
        for ref in learning.get("references") or []:
            if not isinstance(ref, dict):
                continue
            resource_id = str(ref.get("resource_id") or "")
            if not resource_id:
                continue
            entry_id = str(entry.get("id") or "")
            bound_ids.add(entry_id)
            bindings.append((entry_id, scope, resource_id,
                             str(ref.get("source_version") or "")))
            if scope is not None:
                grouped.setdefault(scope, set()).add(resource_id)
    if not bindings:
        return set()
    current = {}
    try:
        from core.conversation_learning import _scope_column

        # Scalar reads must not flush the caller's unrelated pending edits.
        with db.no_autoflush:
            for scope, resource_ids in sorted(grouped.items()):
                rows = db.query(
                    DatasetEntry.id, DatasetEntry.content_hash,
                    DatasetEntry.status,
                ).filter(
                    DatasetEntry.id.in_(sorted(resource_ids)),
                    _scope_column(DatasetEntry.workspace_id, scope[0]),
                    _scope_column(DatasetEntry.tenant_id, scope[1]),
                ).all()
                for row in rows:
                    current[(scope, str(row.id))] = (
                        str(row.content_hash or ""),
                        str(row.status or "active"),
                    )
    except Exception as exc:  # unavailable source cannot certify guidance
        logger.debug("Reference-bound lessons withheld: source check unavailable (%s)",
                     type(exc).__name__)
        return bound_ids
    stale: set = set()
    for entry_id, scope, resource_id, version in bindings:
        found = current.get((scope, resource_id))
        if (found is None or found[1] != "active"
                or not version or found[0] != version):
            stale.add(entry_id)
    return stale





def _teaching_relevance_tokens(query: Optional[str]) -> set:
    """Bounded relevance vocabulary for deciding whether a scoped lesson is
    about this task. Mirrors the existing requirement resolver so an
    unrelated scoped lesson cannot become a blocker."""
    return {
        token for token in re.findall(r"[a-z0-9]{3,}", str(query or "").lower())
        if token not in {
            "the", "and", "for", "with", "this", "that", "please", "can",
            "you", "your", "from", "into", "what", "when", "where", "which",
            "use", "using", "order", "task", "work",
        }
    }


def _lesson_relevance_haystack(entry: Dict[str, Any]) -> str:
    canvas = entry.get("canvas") if isinstance(entry.get("canvas"), dict) else {}
    parts = [
        str(entry.get("topic") or ""),
        _lesson_text(entry),
        str(canvas.get("name") or ""),
        str(canvas.get("label") or ""),
    ]
    # A structured method declares the inputs the user will name. "Qty 2 and
    # Price 7.50" is about the taught pricing method even when the lesson's
    # prose never says "qty" or "price"; the method contract is the relevance
    # evidence, not a phrase list.
    try:
        from core.conversation_learning import method_from_lesson

        method = method_from_lesson(entry)
        if method is not None:
            parts.append(str(getattr(method, "operation", "") or ""))
            parts.append(str(getattr(method, "output_unit", "") or ""))
            for item in getattr(method, "inputs", []) or []:
                parts.append(str(getattr(item, "concept", "") or ""))
                parts.append(str(getattr(item, "column", "") or ""))
                parts.append(str(getattr(item, "unit", "") or ""))
    except Exception:  # noqa: BLE001 — relevance is additive
        pass
    return " ".join(parts).lower()


def _context_allowed_values(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    text = str(value or "").strip()
    return [text] if text else []


def resolve_teaching_contract(
    db: Session,
    agent_id: str,
    *,
    query: Optional[str] = None,
    task_context: Optional[Dict[str, Any]] = None,
    workspace_id: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Structured work-time teaching decision.

    Applicable guidance and unresolved requirements are resolved
    INDEPENDENTLY: a general lesson never hides a relevant scoped lesson
    whose context is missing, and an unrelated scoped lesson never blocks
    the current task. This function is the control signal; prompt text is
    rendered from it by the caller.
    """
    from core.artifact_teaching import evaluate_lesson_context
    from core.conversation_learning import method_from_lesson

    lessons = get_agent_lessons(
        db, str(agent_id), query=query, limit=max(1, int(limit)),
        include_context_bound=True, workspace_id=workspace_id,
    )
    tokens = _teaching_relevance_tokens(query)
    applicable: List[Dict[str, Any]] = []
    required: Dict[str, Dict[str, Any]] = {}
    conflicts: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    method_candidates: List[Dict[str, Any]] = []
    all_context_values: Dict[str, List[str]] = {}
    source_bindings: List[Dict[str, Any]] = []

    for entry in lessons:
        lesson_id = str(entry.get("id") or "")
        revision = int(entry.get("revision") or 1)
        lesson_context = entry.get("context") or {}
        for key, value in (lesson_context or {}).items():
            if key in {"exceptions", "effective_from", "effective_to",
                       "replaces", "field_mappings"}:
                continue
            values = all_context_values.setdefault(str(key), [])
            for allowed in _context_allowed_values(value):
                if allowed not in values:
                    values.append(allowed)
        if lesson_context and tokens:
            haystack = _lesson_relevance_haystack(entry)
            if not any(token in haystack for token in tokens):
                excluded.append({
                    "id": lesson_id, "revision": revision,
                    "reason": "unrelated_to_task",
                })
                continue
        _details = entry.get("details") if isinstance(
            entry.get("details"), dict) else {}
        _learning = _details.get("conversation_learning") if isinstance(
            _details.get("conversation_learning"), dict) else {}
        for _ref in (_learning.get("references") or [])[:20]:
            if not isinstance(_ref, dict):
                continue
            source_bindings.append({
                "lesson_id": lesson_id,
                "resource_id": str(_ref.get("resource_id") or ""),
                "source_version": str(_ref.get("source_version") or ""),
                "relation": str(_ref.get("relation") or ""),
                "resolution_status": str(
                    _ref.get("resolution_status") or ""),
            })
        evaluation = evaluate_lesson_context(
            lesson_context,
            task_context or {},
            workspace_id=workspace_id or entry.get("workspace_id"),
        )
        status = str(evaluation.get("status") or "")
        if status == "applicable":
            applicable.append(entry)
            method = method_from_lesson(entry)
            if method is not None:
                method_candidates.append({
                    "entry": entry,
                    "method": method,
                    "specificity": int(evaluation.get("specificity") or 0),
                    "applicability": evaluation,
                })
            continue
        if status == "needs_context":
            missing = [str(key) for key in (evaluation.get("missing") or [])]
            for key in missing:
                allowed = _context_allowed_values(
                    (lesson_context or {}).get(key))
                row = required.setdefault(key, {
                    "key": key,
                    "allowed_values": [],
                    "lesson_ids": [],
                    "authority": "user_confirmation",
                })
                for value in allowed:
                    if value not in row["allowed_values"]:
                        row["allowed_values"].append(value)
                if lesson_id and lesson_id not in row["lesson_ids"]:
                    row["lesson_ids"].append(lesson_id)
            excluded.append({
                "id": lesson_id, "revision": revision,
                "reason": "missing_required_context",
                "missing": missing,
            })
            continue
        reason = str(evaluation.get("reason") or status or "not_applicable")
        if reason == "context_mismatch":
            for conflict in evaluation.get("conflicts") or []:
                conflicts.append({
                    "lesson_id": lesson_id,
                    "revision": revision,
                    **dict(conflict or {}),
                })
        excluded.append({
            "id": lesson_id, "revision": revision,
            "reason": reason,
            "conflicts": list(evaluation.get("conflicts") or []),
        })

    required_rows = sorted(required.values(), key=lambda row: row["key"])
    consumed = [
        {"id": str(entry.get("id") or ""),
         "revision": int(entry.get("revision") or 1)}
        for entry in applicable if entry.get("id")
    ]
    method_status = "not_applicable"
    method_lessons: List[Dict[str, Any]] = []
    if method_candidates:
        top = max(item["specificity"] for item in method_candidates)
        top_items = [item for item in method_candidates
                     if item["specificity"] == top]
        signatures = {
            json.dumps(item["method"].model_dump(mode="json"), sort_keys=True)
            for item in top_items
        }
        if len(signatures) > 1:
            method_status = "conflict"
        else:
            method_status = "applicable"
            method_lessons = top_items
    # Guidance-only lessons (style, protocol, preference, approach) are
    # applicable teaching even though there is no executable method. They
    # must not be reported as "no_method" — that reads as no teaching at all
    # and hid promoted non-arithmetic lessons from callers.
    guidance_lessons = [
        entry for entry in applicable
        if method_from_lesson(entry) is None
    ]
    if required_rows:
        status = "needs_context"
    elif method_status == "conflict":
        status = "conflict"
    elif method_lessons:
        status = "applicable"
    elif guidance_lessons:
        status = "guidance"
    else:
        status = "no_method"
    return {
        "status": status,
        "applicable_lessons": applicable,
        "guidance_lessons": guidance_lessons,
        "required_context": required_rows,
        "conflicts": conflicts,
        "excluded_lessons": excluded,
        "consumed_lesson_refs": consumed,
        "all_context_values": all_context_values,
        "source_bindings": source_bindings[:80],
        "method_status": method_status,
        "method_lessons": method_lessons,
        "needs_context": bool(required_rows),
        "mismatch": bool(conflicts),
    }


def lesson_context_requirements(
    db: Session,
    agent_id: str,
    task_context: Optional[Dict[str, Any]] = None,
    *,
    workspace_id: Optional[str] = None,
    query: Optional[str] = None,
) -> Dict[str, Any]:
    """Missing context keys for context-bound lessons relevant to this task.

    This is the clarification half of work-time retrieval: when a lesson is
    relevant but cannot be safely applied because the task has not established
    its required context, the caller must ask rather than silently continue.
    """
    resolution = resolve_teaching_contract(
        db, agent_id, query=query, task_context=task_context,
        workspace_id=workspace_id)
    missing = [row["key"] for row in resolution.get("required_context") or []]
    lesson_ids: List[str] = []
    for row in resolution.get("required_context") or []:
        for lesson_id in row.get("lesson_ids") or []:
            if lesson_id not in lesson_ids:
                lesson_ids.append(lesson_id)
    return {
        "missing": sorted(missing),
        "lesson_ids": lesson_ids,
        "conflicts": list(resolution.get("conflicts") or []),
        "needs_context": bool(missing),
        "mismatch": bool(resolution.get("conflicts")),
        "required_context": list(resolution.get("required_context") or []),
        "excluded_lessons": list(resolution.get("excluded_lessons") or []),
    }


def _lesson_in_scope(entry: Dict[str, Any], goal_id: Optional[str]) -> bool:
    """True when this lesson applies while working ``goal_id``.

    Only lessons explicitly scoped to a goal are excluded — everything else
    (and everything written before scope existed) is global guidance and
    always applies."""
    if not isinstance(entry, dict) or entry.get("scope") != "goal":
        return True
    return bool(goal_id) and str(entry.get("goal_id") or "") == str(goal_id)


def list_agent_lessons(
    db: Session,
    agent_id: str,
    goal_id: Optional[str] = None,
    limit: int = 20,
) -> List[Dict[str, Any]]:
    """The agent's permanent lessons for DISPLAY, newest first, with scope.

    Powers the goal-run page's "what has it learned" list: unlike
    ``get_agent_lessons`` this returns a flat, render-ready shape and can be
    asked for one goal's view (that goal's scoped lessons + the agent's
    global guidance). Fault-isolated → []."""
    out: List[Dict[str, Any]] = []
    for entry in _permanent_lessons(db, agent_id):
        if not _lesson_in_scope(entry, goal_id):
            continue
        out.append({
            "id": entry.get("id"),
            "text": _lesson_text(entry),
            "scope": entry.get("scope") or "global",
            "goal_id": entry.get("goal_id"),
            "source": entry.get("source"),
            "topic": entry.get("topic") or entry.get("observation_type"),
            "applies_to": list(entry.get("applies_to") or []),
            "format_spec": dict(entry.get("format_spec") or {}),
            "conditions": dict(entry.get("conditions") or {}),
            "context": dict(entry.get("context") or {}),
            "workspace_id": entry.get("workspace_id"),
            "revision": entry.get("revision") or 1,
            "format_errors": list(entry.get("format_errors") or []),
            "unsupported_format_keys": list(
                entry.get("unsupported_format_keys") or []),
            "learned_at": entry.get("learned_at"),
        })
        if len(out) >= max(0, limit):
            break
    return out


# ---------------------------------------------------------------------------
# Teaching-point editing (canvas Training tab)
# ---------------------------------------------------------------------------
# The journal is the read side of the teach channel; a lesson that is wrong,
# duplicated, or superseded must be CORRECTABLE in place, not only appendable —
# a permanent lesson is injected into every later turn, so a typo outlives the
# mistake it was meant to fix. Entries written before ids existed are addressed
# by position ("log:<index>"); the first edit mints a real id so later edits
# survive log trimming (the append path drops the OLDEST rows, which shifts
# every positional handle).


def teaching_point_id(entry: Any, index: int) -> str:
    """The stable handle for one log entry — the stored uuid, or the legacy
    positional id for rows written before ids existed."""
    if isinstance(entry, dict):
        stored = entry.get("id")
        if isinstance(stored, str) and stored:
            return stored
    return f"log:{index}"


def resolve_teaching_point(
    agent: AgentRegistry, point_id: str
) -> Optional[Tuple[int, Dict[str, Any]]]:
    """``(index, entry)`` for a teaching-point handle, or None when it does
    not exist on this agent.

    Accepts a stored uuid or a legacy "log:<index>" positional id. A
    positional handle stops resolving once its row carries a real id (the
    uuid is then the only addressing), so a stale index can never rewrite a
    different lesson after the log shifts.
    """
    config = agent.configuration if isinstance(agent.configuration, dict) else {}
    learning = config.get("learning") if isinstance(config.get("learning"), dict) else {}
    log = learning.get("log") if isinstance(learning, dict) else None
    if not isinstance(log, list):
        return None
    pid = str(point_id or "")
    if pid.startswith("log:"):
        try:
            index = int(pid[4:])
        except ValueError:
            return None
        if (
            0 <= index < len(log)
            and isinstance(log[index], dict)
            and not log[index].get("id")
        ):
            return index, log[index]
        return None
    for index, entry in enumerate(log):
        if isinstance(entry, dict) and entry.get("id") == pid:
            return index, entry
    return None


_TEACHING_EVENT_TYPE = "teaching_point_history"
_TEACHING_ACTIONS = ("corrected", "withdrawn")


def _teaching_resource(agent_id: str) -> str:
    return f"agent:{agent_id}/teaching-points"


def _normalize_reason(reason: Optional[str]) -> Optional[str]:
    if reason is None:
        return None
    text = str(reason).strip()
    return text[:500] if text else None


def _entry_source_run_id(entry: Dict[str, Any]) -> Optional[str]:
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    provenance = (
        entry.get("provenance")
        if isinstance(entry.get("provenance"), dict) else {}
    )
    learning = (
        details.get("conversation_learning")
        if isinstance(details.get("conversation_learning"), dict) else {}
    )
    for candidate in (
        provenance.get("source_run_id"),
        entry.get("source_run_id"),
        details.get("source_run_id"),
        learning.get("source_run_id"),
    ):
        if candidate is not None and str(candidate).strip():
            return str(candidate).strip()[:200]
    return None


def _changed_teaching_fields(
    before: Dict[str, Any], after: Dict[str, Any]
) -> List[str]:
    changed: List[str] = []
    if _lesson_text(before) != _lesson_text(after):
        changed.append("text")
    if str(before.get("topic") or "") != str(after.get("topic") or ""):
        changed.append("topic")
    if list(before.get("applies_to") or []) != list(after.get("applies_to") or []):
        changed.append("applies_to")
    for key in ("format_spec", "conditions", "context"):
        if dict(before.get(key) or {}) != dict(after.get(key) or {}):
            changed.append(key)
    return changed


@contextmanager
def _serialized_write(db: Session, agent_id: Optional[str] = None):
    """Serialize the read-modify-write and roll back any rejected change."""
    state = {"committed": False}
    is_sqlite = (
        getattr(getattr(db.get_bind(), "dialect", None), "name", "") == "sqlite"
    )
    if is_sqlite and agent_id is not None:
        # SQLite has no row-level FOR UPDATE. A no-op UPDATE of the target row
        # takes SQLite's write lock inside the current transaction before the
        # fresh read; lock failures propagate rather than being swallowed.
        table = AgentRegistry.__table__
        db.execute(
            table.update()
            .where(table.c.id == agent_id)
            .values({table.c.id: table.c.id})
        )
    try:
        yield state
    finally:
        if not state["committed"]:
            try:
                db.rollback()
            except Exception:
                pass


def _fresh_locked_agent(
    db: Session,
    agent_id: str,
    *,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
) -> Optional[AgentRegistry]:
    query = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id)
    is_sqlite = (
        getattr(getattr(db.get_bind(), "dialect", None), "name", "") == "sqlite"
    )
    if not is_sqlite:
        query = query.with_for_update()
    agent = query.populate_existing().first()
    if agent is None:
        return None
    if tenant_id is not None and (agent.tenant_id or "default") != tenant_id:
        return None
    if workspace_id is not None and (
        (agent.workspace_id or "default") != workspace_id
    ):
        return None
    return agent


def _append_teaching_event(
    db: Session,
    agent: AgentRegistry,
    *,
    point_id: str,
    action: str,
    actor_id: Optional[str],
    reason: Optional[str],
    from_revision: int,
    to_revision: Optional[int],
    before_text: str,
    after_text: Optional[str],
    source_run_id: Optional[str],
    changed_fields: Sequence[str],
) -> None:
    if not actor_id:
        return
    metadata = {
        "agent_id": str(agent.id),
        "point_id": str(point_id),
        "action": action,
        "reason": reason,
        "from_revision": int(from_revision),
        "to_revision": to_revision,
        "before_text": str(before_text or ""),
        "after_text": after_text,
        "source_run_id": source_run_id,
        "changed_fields": [str(field) for field in changed_fields],
    }
    db.add(AuditLog(
        event_type=_TEACHING_EVENT_TYPE,
        security_level="low",
        threat_level="low",
        timestamp=datetime.now(timezone.utc),
        user_id=str(actor_id),
        tenant_id=agent.tenant_id,
        workspace_id=agent.workspace_id,
        resource=_teaching_resource(agent.id),
        action=action,
        description=(
            "Teaching point corrected" if action == "corrected"
            else "Teaching point withdrawn"
        ),
        metadata_json=json.dumps(metadata, ensure_ascii=False, default=str),
        success=True,
    ))


def _iso_timestamp(value: Any) -> Optional[str]:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def get_teaching_history(
    db: Session,
    agent_id: str,
    *,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """Newest-first audit history for an agent's teaching points (max 100)."""
    if tenant_id is None or workspace_id is None:
        agent = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id).first()
        if agent is None:
            return []
        if tenant_id is None:
            tenant_id = agent.tenant_id
        if workspace_id is None:
            workspace_id = agent.workspace_id
    rows = (
        db.query(AuditLog)
        .filter(
            AuditLog.event_type == _TEACHING_EVENT_TYPE,
            AuditLog.resource == _teaching_resource(agent_id),
            AuditLog.tenant_id == tenant_id,
            AuditLog.workspace_id == workspace_id,
        )
        .order_by(AuditLog.timestamp.desc())
        .limit(min(max(int(limit), 0), 100))
        .all()
    )
    events: List[Dict[str, Any]] = []
    for row in rows:
        try:
            meta = json.loads(row.metadata_json or "{}")
        except Exception:
            continue
        if not isinstance(meta, dict):
            continue
        action = str(row.action or meta.get("action") or "")
        if action not in _TEACHING_ACTIONS:
            continue
        to_revision = meta.get("to_revision")
        if to_revision is not None:
            try:
                to_revision = int(to_revision)
            except (TypeError, ValueError):
                to_revision = None
        try:
            from_revision = int(meta.get("from_revision") or 1)
        except (TypeError, ValueError):
            from_revision = 1
        changed = meta.get("changed_fields")
        events.append({
            "id": str(row.id),
            "point_id": str(meta.get("point_id") or ""),
            "action": action,
            "actor_id": str(row.user_id) if row.user_id is not None else None,
            "at": _iso_timestamp(row.timestamp),
            "reason": (
                meta.get("reason") if isinstance(meta.get("reason"), str) else None
            ),
            "from_revision": from_revision,
            "to_revision": to_revision,
            "before_text": str(meta.get("before_text") or ""),
            "after_text": (
                str(meta.get("after_text"))
                if meta.get("after_text") is not None else None
            ),
            "source_run_id": (
                str(meta.get("source_run_id"))
                if meta.get("source_run_id") is not None else None
            ),
            "changed_fields": (
                [str(item) for item in changed] if isinstance(changed, list) else []
            ),
        })
    return events


def _commit_log(db: Session, agent: AgentRegistry, log: List[Any]) -> None:
    """Persist a rewritten lesson log. Fresh-dict assign + flag_modified so
    the JSON column actually flushes (same contract as journal_standing_lesson)."""
    from sqlalchemy.orm.attributes import flag_modified

    config = dict(agent.configuration) if isinstance(agent.configuration, dict) else {}
    learning = dict(config.get("learning") or {})
    if len(log) > MAX_LOG_ENTRIES:
        del log[:-MAX_LOG_ENTRIES]
    learning["log"] = list(log)
    learning["pathways_used"] = sorted(
        {str(e.get("source") or "observation") for e in log if isinstance(e, dict)}
    )
    config["learning"] = learning
    agent.configuration = config
    flag_modified(agent, "configuration")
    db.commit()


def update_teaching_point(
    db: Session,
    agent_id: str,
    point_id: str,
    *,
    text: Optional[str] = None,
    topic: Optional[str] = None,
    applies_to: Optional[Sequence[str]] = None,
    format_spec: Optional[Dict[str, Any]] = None,
    conditions: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
    reason: Optional[str] = None,
    expected_revision: Optional[int] = None,
    actor_id: Optional[str] = None,
    source_run_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    actor_tenant_id: Optional[str] = None,
    actor_workspace_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Rewrite one teaching point in place (its text and, for teacher
    lessons, its topic). Never raises — returns a service-shaped result.

    An edit is a CORRECTION, not new learning: ``learned_at`` is preserved,
    no confidence nudge is applied, and ``edited_at`` records the change. The
    rewritten text is what ``get_agent_lessons`` injects from now on. Every
    accepted edit increments ``revision`` exactly once, based on the original
    entry revision (defaulting to 1), regardless of which fields changed.
    """
    reason = _normalize_reason(reason)
    scoped_tenant = (
        actor_tenant_id if actor_tenant_id is not None else tenant_id
    )
    scoped_workspace = (
        actor_workspace_id if actor_workspace_id is not None else workspace_id
    )
    with _serialized_write(db, agent_id) as tx:
        agent = _fresh_locked_agent(
            db, agent_id,
            tenant_id=scoped_tenant,
            workspace_id=scoped_workspace,
        )
        if agent is None:
            return {"status": "error", "reason": "agent_not_found"}
        resolved = resolve_teaching_point(agent, point_id)
        if resolved is None:
            return {"status": "error", "reason": "point_not_found"}
        index, entry = resolved
        entry_revision = int(entry.get("revision") or 1)
        if expected_revision is not None and int(expected_revision) != entry_revision:
            return {
                "status": "error",
                "reason": "stale_revision",
                "current_revision": entry_revision,
            }

        new_text = text.strip() if isinstance(text, str) else None
        new_topic = topic.strip() if isinstance(topic, str) else None
        if new_text == "":
            return {"status": "error", "reason": "empty_lesson"}
        if new_topic == "":
            new_topic = None
        if (
            new_text is None and new_topic is None
            and applies_to is None and format_spec is None and conditions is None
            and context is None
        ):
            return {"status": "error", "reason": "nothing_to_update"}
        # observation_type classifies the entry (human_correction IS standing
        # guidance, hitl_approval is not) — a topic edit must not silently change
        # how the lesson is applied at work time.
        if new_topic is not None and entry.get("source") == "observation":
            return {"status": "error", "reason": "topic_not_editable"}

        config = agent.configuration if isinstance(agent.configuration, dict) else {}
        learning = config.get("learning") if isinstance(config.get("learning"), dict) else {}
        log = list(learning.get("log") or [])

        updated: Dict[str, Any] = dict(entry)
        if new_text is not None:
            if updated.get("source") == "observation":
                updated["summary"] = new_text[:1000]
            else:
                updated["lesson"] = new_text[:2000]
        if new_topic is not None:
            updated["topic"] = new_topic[:200]
        if applies_to is not None or format_spec is not None or conditions is not None:
            merged_spec = dict(updated.get("format_spec") or {})
            merged_spec.update(format_spec or {})
            normalized = _artifact_lesson_fields(
                applies_to=(applies_to if applies_to is not None
                            else updated.get("applies_to")),
                format_spec=merged_spec,
                conditions=(conditions if conditions is not None
                            else updated.get("conditions")),
                context=(context if context is not None
                         else updated.get("context")),
            )
            if normalized.get("format_errors"):
                return {
                    "status": "error",
                    "reason": "invalid_format_spec",
                    "errors": normalized["format_errors"],
                }
            for key in ("applies_to", "format_spec", "conditions",
                        "unsupported_format_keys", "format_errors"):
                updated.pop(key, None)
            updated.update(normalized)
        elif context is not None:
            from core.artifact_teaching import normalize_lesson_context

            normalized_context = normalize_lesson_context(context)
            if not normalized_context:
                return {"status": "error", "reason": "empty_context"}
            merged_context = dict(updated.get("context") or {})
            new_mappings = normalized_context.get("field_mappings")
            if isinstance(new_mappings, list):
                existing_mappings = [
                    dict(item) for item in (merged_context.get("field_mappings") or [])
                    if isinstance(item, dict)
                ]
                merged_by_key = {
                    (str(item.get("concept") or "").lower(),
                     str(item.get("sheet") or "")): dict(item)
                    for item in existing_mappings
                }
                for item in new_mappings:
                    if isinstance(item, dict):
                        merged_by_key[(
                            str(item.get("concept") or "").lower(),
                            str(item.get("sheet") or ""),
                        )] = dict(item)
                normalized_context = dict(normalized_context)
                normalized_context["field_mappings"] = list(merged_by_key.values())
            merged_context.update(normalized_context)
            updated["context"] = merged_context
        updated["revision"] = entry_revision + 1
        updated["id"] = updated.get("id") or _new_entry_id()
        updated["edited_at"] = datetime.now(timezone.utc).isoformat()
        changed_fields = _changed_teaching_fields(entry, updated)
        _append_teaching_event(
            db, agent,
            point_id=updated["id"],
            action="corrected",
            actor_id=actor_id,
            reason=reason,
            from_revision=entry_revision,
            to_revision=updated["revision"],
            before_text=_lesson_text(entry),
            after_text=_lesson_text(updated),
            source_run_id=(
                str(source_run_id).strip()[:200] if source_run_id else
                _entry_source_run_id(entry)
            ),
            changed_fields=changed_fields,
        )

        log[index] = updated
        _commit_log(db, agent, log)
        tx["committed"] = True
        return {"status": "ok", "point_id": updated["id"], "entry": updated}


def delete_teaching_point(
    db: Session,
    agent_id: str,
    point_id: str,
    *,
    reason: Optional[str] = None,
    expected_revision: Optional[int] = None,
    actor_id: Optional[str] = None,
    source_run_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    actor_tenant_id: Optional[str] = None,
    actor_workspace_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Drop one teaching point from the agent's log. Used for junk/duplicate
    lessons that would otherwise be injected at work time forever. Never
    raises — returns a service-shaped result."""
    reason = _normalize_reason(reason)
    scoped_tenant = (
        actor_tenant_id if actor_tenant_id is not None else tenant_id
    )
    scoped_workspace = (
        actor_workspace_id if actor_workspace_id is not None else workspace_id
    )
    with _serialized_write(db, agent_id) as tx:
        agent = _fresh_locked_agent(
            db, agent_id,
            tenant_id=scoped_tenant,
            workspace_id=scoped_workspace,
        )
        if agent is None:
            return {"status": "error", "reason": "agent_not_found"}
        resolved = resolve_teaching_point(agent, point_id)
        if resolved is None:
            return {"status": "error", "reason": "point_not_found"}
        index, entry = resolved
        entry_revision = int(entry.get("revision") or 1)
        if expected_revision is not None and int(expected_revision) != entry_revision:
            return {
                "status": "error",
                "reason": "stale_revision",
                "current_revision": entry_revision,
            }

        config = agent.configuration if isinstance(agent.configuration, dict) else {}
        learning = config.get("learning") if isinstance(config.get("learning"), dict) else {}
        log = list(learning.get("log") or [])
        del log[index]
        withdrawn_id = teaching_point_id(entry, index)
        _append_teaching_event(
            db, agent,
            point_id=withdrawn_id,
            action="withdrawn",
            actor_id=actor_id,
            reason=reason,
            from_revision=entry_revision,
            to_revision=None,
            before_text=_lesson_text(entry),
            after_text=None,
            source_run_id=(
                str(source_run_id).strip()[:200] if source_run_id else
                _entry_source_run_id(entry)
            ),
            changed_fields=[],
        )
        _commit_log(db, agent, log)
        tx["committed"] = True
        return {"status": "ok", "point_id": withdrawn_id}


def journal_standing_lesson_entry(
    db: Session,
    agent_id: str,
    lesson: str,
    *,
    source: str = "observation",
    observation_type: Optional[str] = "human_correction",
    topic: Optional[str] = None,
    teacher_agent_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    canvas_context: Optional[Dict[str, Any]] = None,
    scope: str = "global",
    goal_id: Optional[str] = None,
    decision_options: Optional[Sequence[str]] = None,
    applies_to: Optional[Sequence[str]] = None,
    format_spec: Optional[Dict[str, Any]] = None,
    conditions: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
    workspace_id: Optional[str] = None,
    commit: bool = True,
    provenance: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Append a permanent lesson DIRECTLY to an agent's registry lesson log —
    status-independent, so a taught rule reaches SUPERVISED and graduated
    hires too (StudentLearningService's instance methods only accept
    STUDENT-status agents, but "the supervisor's correction IS the approval
    for their own agent" — commit eaaa8b71a's rationale, generalized to
    every teaching surface). Deduped against the existing log so repeated
    identical lessons don't stack. Fresh-dict assign + flag_modified so the
    JSON column actually flushes.

    Returns the appended entry (whose ``id`` is the teaching-point handle
    the Training tab and the chat confirmation chip address) or None when
    the agent is missing or the lesson is empty/duplicate; raises nothing.
    """
    text = str(lesson or "").strip()
    if not text or not agent_id:
        return None
    try:
        agent = db.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id).first()
        if agent is None:
            return None
        existing = {
            _lesson_text(e) for e in get_agent_lessons(db, agent_id, limit=50)
        }
        if text in existing:
            return None

        if source == "teacher":
            entry: Dict[str, Any] = {
                "id": _new_entry_id(),
                "source": "teacher",
                "teacher_agent_id": teacher_agent_id or "human_supervisor",
                "topic": topic or "general",
                "lesson": text[:2000],
                "learned_at": datetime.now(timezone.utc).isoformat(),
            }
            if provenance:
                entry["provenance"] = dict(provenance)
            # Structured provenance is part of the lesson, not a second
            # store: reference-bound candidates carry their method and
            # resource versions here so work-time application can validate
            # them. Ordinary teacher lessons simply omit it.
            if details:
                entry["details"] = dict(details)
        else:
            entry = {
                "id": _new_entry_id(),
                "source": "observation",
                "observation_type": observation_type or "human_correction",
                "summary": text[:1000],
                "details": dict(details or {}),
                "learned_at": datetime.now(timezone.utc).isoformat(),
            }
        if canvas_context:
            entry["canvas"] = canvas_context
        # Scope: a lesson taught against ONE goal applies only while working
        # that goal; everything else is global guidance. Absent scope (rows
        # written before this existed) reads as global.
        if scope == "goal" and goal_id:
            entry["scope"] = "goal"
            entry["goal_id"] = str(goal_id)
        else:
            entry["scope"] = "global"
        if decision_options:
            cleaned_decisions = [
                str(option).strip() for option in decision_options
                if str(option or "").strip()
            ][:20]
            if cleaned_decisions:
                entry["decision_options"] = cleaned_decisions
        entry.update(_artifact_lesson_fields(
            applies_to=applies_to, format_spec=format_spec,
            conditions=conditions, context=context,
        ))
        if workspace_id:
            entry["workspace_id"] = str(workspace_id)

        from sqlalchemy.orm.attributes import flag_modified

        config = agent.configuration if isinstance(agent.configuration, dict) else {}
        learning = dict(config.get("learning") or {})
        log = list(learning.get("log") or [])
        log.append(entry)
        if len(log) > MAX_LOG_ENTRIES:
            del log[:-MAX_LOG_ENTRIES]
        learning["log"] = log
        learning["last_learned_at"] = entry["learned_at"]
        config = {**config, "learning": learning}
        agent.configuration = config
        flag_modified(agent, "configuration")
        if commit:
            db.commit()
        return entry
    except Exception as e:
        logger.debug(f"standing-lesson journal skipped for {agent_id}: {e}")
        return None


def journal_standing_lesson(
    db: Session,
    agent_id: str,
    lesson: str,
    *,
    source: str = "observation",
    observation_type: Optional[str] = "human_correction",
    topic: Optional[str] = None,
    teacher_agent_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    canvas_context: Optional[Dict[str, Any]] = None,
    scope: str = "global",
    goal_id: Optional[str] = None,
) -> bool:
    """Boolean face of :func:`journal_standing_lesson_entry` — the shape every
    existing caller (canvas corrections, teaching circuits, goal runs) already
    depends on. True when the lesson landed, False when it was empty, a
    duplicate, or the agent is missing."""
    return journal_standing_lesson_entry(
        db, agent_id, lesson,
        source=source,
        observation_type=observation_type,
        topic=topic,
        teacher_agent_id=teacher_agent_id,
        details=details,
        canvas_context=canvas_context,
        scope=scope,
        goal_id=goal_id,
    ) is not None


def learn_user_style(
    db: Session,
    agent_id: str,
    user_id: str,
    signature_html: str,
    style_notes: str = "",
) -> Dict[str, Any]:
    """Record/refresh a user's email formatting style as a PERMANENT lesson
    for the agent (work-time injected alongside teacher lessons).

    Used when an agent sends email on a user's behalf: the agent should
    draft in THAT user's format — their signature, fonts, and closing
    style. One entry per (agent, user): refreshed in place, never
    accumulated, so style edits propagate and the log stays clean.
    """
    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == agent_id
    ).first()
    if agent is None:
        return {"status": "error", "reason": "agent_not_found"}

    config = agent.configuration if isinstance(agent.configuration, dict) else {}
    learning = config.setdefault("learning", {})
    log = learning.setdefault("log", [])

    entry = {
        "id": _new_entry_id(),
        "source": "observation",
        "observation_type": "user_style",
        "topic": "email_style",
        "user_id": user_id,
        "summary": (
            "Email style for this user: draft in their format — use their "
            "styled signature block verbatim at the end of every email, "
            "match their font and closing style."
            + (f" {style_notes}" if style_notes else "")
        ),
        "details": {"user_id": user_id, "signature_html": (signature_html or "")[:2000]},
        "learned_at": datetime.now(timezone.utc).isoformat(),
    }
    log[:] = [
        e for e in log
        if not (isinstance(e, dict) and e.get("observation_type") == "user_style"
                and (e.get("details") or {}).get("user_id") == user_id)
    ]
    log.append(entry)
    if len(log) > MAX_LOG_ENTRIES:
        del log[:-MAX_LOG_ENTRIES]
    learning["last_learned_at"] = entry["learned_at"]
    learning["pathways_used"] = sorted({e.get("source", "observation") for e in log})
    config["learning"] = learning
    agent.configuration = config
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(agent, "configuration")
    db.commit()
    return {"status": "ok", "topic": "email_style"}


def format_lessons_block(lessons: List[Dict[str, Any]]) -> str:
    """Render lessons as a bounded prompt block asserting their permanence.

    The framing matters: general memory disclaimers ("may be stale") must not
    weaken standing instructions, so this block says explicitly that these
    are durable teacher guidance. Empty string when there are no lessons."""
    if not lessons:
        return ""
    lines: List[str] = []
    used = 0
    for i, entry in enumerate(lessons, 1):
        entry = entry or {}
        topic = str(entry.get("topic") or "general")
        text = " ".join(_lesson_text(entry).split())
        if not text:
            continue
        if len(text) > _LESSON_TEXT_CHARS:
            text = text[:_LESSON_TEXT_CHARS] + "…"
        line = f"{i}. [{topic}] {text}"
        # The canvas the lesson was taught on — the agent should know what
        # the lesson's subject looks like without being able to ask.
        canvas = entry.get("canvas") if isinstance(entry.get("canvas"), dict) else {}
        if canvas.get("name"):
            label = str(canvas.get("label") or canvas.get("canvas_type") or "").strip()
            line += f" — taught on canvas \"{canvas['name']}\"" + (f" ({label})" if label else "")
        # SIBLING LESSON: taught to another agent in this workspace, injected
        # here because it applies to the work regardless of which agent the
        # operator happened to address. Labelled so the model can attribute it
        # instead of presenting another hire's instruction as its own.
        if entry.get("_source_agent_id"):
            line += (
                " — taught to a DIFFERENT agent in this workspace; "
                "workspace background only, not authority for this task")
        applies_to = [str(item) for item in (entry.get("applies_to") or [])]
        if applies_to:
            line += f" [applies to: {', '.join(applies_to)}]"
        if entry.get("format_spec"):
            from core.artifact_teaching import format_spec_summary

            line += " [format: " + format_spec_summary(
                dict(entry["format_spec"])) + "]"
        if entry.get("context"):
            context_text = ", ".join(
                f"{key}={value}" for key, value in
                dict(entry["context"]).items()
                if key != "exceptions"
            )
            if context_text:
                line += " [applies when: " + context_text + "]"
        provenance = (
            (entry.get("details") or {}).get("conversation_learning")
            if isinstance(entry.get("details"), dict) else None
        )
        if isinstance(provenance, dict):
            lesson_id = str(entry.get("id") or "")
            if lesson_id:
                line += (
                    f" [lesson id {lesson_id} rev "
                    f"{entry.get('revision') or 1}]")
            candidate_id = str(provenance.get("candidate_id") or "")
            if candidate_id:
                line += f" [candidate {candidate_id}]"
            method = provenance.get("method")
            if isinstance(method, dict):
                inputs = ", ".join(
                    f"{item.get('concept')}={item.get('column')}"
                    + (f" ({item.get('unit')})" if item.get("unit") else "")
                    for item in (method.get("inputs") or [])
                    if isinstance(item, dict)
                )
                line += (
                    f" [method: {method.get('operation') or 'unresolved'}"
                    f"({inputs})"
                    + (f" -> {method.get('output_unit')}"
                       if method.get("output_unit") else "")
                    + "]")
        if entry.get("format_errors"):
            line += " [unsupported format: " + ", ".join(
                str(item) for item in entry["format_errors"]) + "]"
        if used + len(line) + 1 > _LESSON_BLOCK_CHARS:
            break
        lines.append(line)
        used += len(line) + 1
    if not lines:
        return ""
    header = (
        "TRAINING LESSONS — PERMANENT INSTRUCTIONS you were taught by your "
        "supervisor/mentor. This is standing guidance for ALL your work (it "
        "does not expire): apply it to the current task, match the preferences "
        "it describes, and never contradict it unless the user explicitly "
        "overrides it in this conversation:\n"
    )
    return header + "\n".join(lines)


class StudentLearningService:
    """Records learning for STUDENT agents from teachers and observation."""

    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------
    # Teacher pathway
    # ------------------------------------------------------------------

    def learn_from_teacher(
        self,
        student_agent_id: str,
        teacher_agent_id: str,
        lesson: str,
        topic: Optional[str] = None,
        canvas_context: Optional[Dict[str, Any]] = None,
        scope: str = "global",
        goal_id: Optional[str] = None,
        decision_options: Optional[Sequence[str]] = None,
        applies_to: Optional[Sequence[str]] = None,
        format_spec: Optional[Dict[str, Any]] = None,
        conditions: Optional[Dict[str, Any]] = None,
        context: Optional[Dict[str, Any]] = None,
        workspace_id: Optional[str] = None,
        commit: bool = True,
        provenance: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Record a teacher-delivered lesson (fast path). ``canvas_context``
        (see build_canvas_context) pins the lesson to the canvas it was
        taught on so retrieval can recall the subject, not just the rule.
        ``scope``/``goal_id`` mark a lesson that is true only for ONE goal
        (see journal_standing_lesson_entry)."""
        student = self._get_student(student_agent_id)
        if student is None:
            return {"status": "error", "reason": "student_not_found"}

        entry = {
            "id": _new_entry_id(),
            "source": "teacher",
            "teacher_agent_id": teacher_agent_id,
            "topic": topic or "general",
            "lesson": lesson[:2000],
            "learned_at": datetime.now(timezone.utc).isoformat(),
        }
        if canvas_context:
            entry["canvas"] = canvas_context
        if scope == "goal" and goal_id:
            entry["scope"] = "goal"
            entry["goal_id"] = str(goal_id)
        else:
            entry["scope"] = "global"
        if decision_options:
            cleaned_decisions = [
                str(option).strip() for option in decision_options
                if str(option or "").strip()
            ][:20]
            if cleaned_decisions:
                entry["decision_options"] = cleaned_decisions
        entry.update(_artifact_lesson_fields(
            applies_to=applies_to, format_spec=format_spec,
            conditions=conditions, context=context,
        ))
        if workspace_id:
            entry["workspace_id"] = str(workspace_id)
        if provenance:
            entry["provenance"] = dict(provenance)
        result = self._apply_learning(
            student, entry, boost=_TEACHER_BOOST, commit=commit)

        # Pedagogy circuit: a taught lesson is a POSITIVE exposure for its
        # topic — it builds mastery so the pedagogy scaffolding withdraws
        # (that is the point of teaching). Best-effort: the journal +
        # confidence above are the contract; mastery tracking must never
        # break lesson intake.
        if result.get("status") == "ok" and commit:
            try:
                from core.agent_pedagogy import PedagogicalFramework

                PedagogicalFramework(self.db).record_mastery_exposure(
                    student,
                    entry["topic"],
                    positive=True,
                    note=entry["lesson"][:200],
                    commit=commit,
                )
            except Exception as e:
                logger.debug(f"mastery exposure skipped: {e}")

        return result

    # ------------------------------------------------------------------
    # Observation pathway
    # ------------------------------------------------------------------

    def learn_from_observation(
        self,
        student_agent_id: str,
        observation_type: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        *, commit: bool = True,
    ) -> Dict[str, Any]:
        """Record something the student learned by watching the workspace.

        observation_type: e.g. "hitl_approval", "workflow_execution",
        "peer_agent_run", "human_correction".
        """
        student = self._get_student(student_agent_id)
        if student is None:
            return {"status": "error", "reason": "student_not_found"}

        entry = {
            "id": _new_entry_id(),
            "source": "observation",
            "observation_type": observation_type,
            "summary": summary[:1000],
            "details": details or {},
            "learned_at": datetime.now(timezone.utc).isoformat(),
        }
        return self._apply_learning(student, entry, boost=_OBSERVATION_BOOST, commit=commit)

    def observe_workspace(
        self,
        student_agent_id: str,
        workspace_id: str = "default",
        limit: int = 20,
    ) -> Dict[str, Any]:
        """Mine recent workspace events relevant to the student and learn
        from them in one batch. Returns how many observations were absorbed.

        Relevance: HITL approvals whose action_type overlaps the student's
        registered capabilities, and recent workflow runs in the workspace.
        """
        student = self._get_student(student_agent_id)
        if student is None:
            return {"status": "error", "reason": "student_not_found"}

        capabilities = set(student.capabilities or [])
        absorbed = 0

        try:
            from core.models import HITLAction, WorkflowExecutionLog

            approvals = (
                self.db.query(HITLAction)
                .filter(
                    HITLAction.workspace_id == workspace_id,
                    HITLAction.status == "approved",
                )
                .order_by(HITLAction.created_at.desc())
                .limit(limit)
                .all()
            )
            for approval in approvals:
                action = approval.action_type or ""
                relevant = bool(capabilities) and any(
                    action in cap or cap in action for cap in capabilities
                )
                self.learn_from_observation(
                    student_agent_id,
                    "hitl_approval",
                    f"A human approved '{action}'"
                    + (" matching the student's capability" if relevant else " in the workspace")
                    + (f": {approval.reason}" if approval.reason else ""),
                    details={"action_type": action, "relevant": relevant},
                )
                absorbed += 1

            runs = (
                self.db.query(WorkflowExecutionLog)
                .order_by(WorkflowExecutionLog.start_time.desc())
                .limit(limit)
                .all()
            )
            for run in runs:
                if run.status != "completed":
                    continue
                self.learn_from_observation(
                    student_agent_id,
                    "workflow_execution",
                    f"Observed workflow {run.workflow_id} step '{run.step_id}' complete successfully",
                    details={"workflow_id": run.workflow_id, "step_id": run.step_id},
                )
                absorbed += 1
        except Exception as e:
            logger.warning(f"Workspace observation mining partially failed: {e}")

        return {"status": "ok", "observations_absorbed": absorbed}

    # ------------------------------------------------------------------
    # Automated observation triggers
    # ------------------------------------------------------------------

    @staticmethod
    def relevant_to(student: AgentRegistry, action_type: str) -> bool:
        """Whether an action type is relevant for this student to observe.

        Students are role-based by design: capabilities first; if none are
        registered, the student's role (template specialty keywords) filters;
        a roleless generic student observes everything.
        """
        capabilities = set(student.capabilities or [])
        action = (action_type or "").lower()
        if capabilities:
            return any(action in cap.lower() or cap.lower() in action for cap in capabilities)

        config = student.configuration if isinstance(student.configuration, dict) else {}
        role = (config.get("role") or "").lower()
        if role and role != "general":
            from core.guided_automation_service import _TEMPLATE_KEYWORDS
            keywords = _TEMPLATE_KEYWORDS.get(role)
            if keywords:
                return any(kw in action or action in kw.replace(" ", "_") for kw in keywords)
        return True  # generic students observe everything

    def dispatch_observation_event(
        self,
        workspace_id: str,
        observation_type: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        action_type: Optional[str] = None,
    ) -> int:
        """Fan a single workspace event out to every STUDENT agent that
        should observe it (relevance-filtered by capability overlap).

        Returns how many students learned. Synchronous and cheap — designed
        to be called from event hooks (HITL resolution, workflow completion).
        """
        students = self.db.query(AgentRegistry).filter(
            AgentRegistry.status == AgentStatus.STUDENT.value,
            AgentRegistry.workspace_id == workspace_id,
        ).all()

        count = 0
        for student in students:
            if action_type and not self.relevant_to(student, action_type):
                continue
            result = self.learn_from_observation(
                student.id, observation_type, summary, details=details
            )
            if result.get("status") == "ok":
                count += 1
        return count

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _get_student(self, student_agent_id: str) -> Optional[AgentRegistry]:
        student = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == student_agent_id
        ).first()
        if student is None:
            logger.warning(f"Learning target agent {student_agent_id} not found")
            return None
        if student.status != AgentStatus.STUDENT.value:
            # Non-students have graduated beyond spoon-feeding; learning
            # continues through the normal execution/confidence loop.
            logger.info(f"Learning skipped for {student_agent_id}: status {student.status} (not STUDENT)")
            return None
        return student

    def _apply_learning(
        self, student: AgentRegistry, entry: Dict[str, Any], boost: float,
        *, commit: bool = True,
    ) -> Dict[str, Any]:
        from sqlalchemy.orm.attributes import flag_modified

        config = student.configuration if isinstance(student.configuration, dict) else {}
        learning = config.setdefault("learning", {})
        log: List[Dict[str, Any]] = learning.setdefault("log", [])
        log.append(entry)
        if len(log) > MAX_LOG_ENTRIES:
            del log[:-MAX_LOG_ENTRIES]
        learning["last_learned_at"] = entry["learned_at"]
        learning["pathways_used"] = sorted({e["source"] for e in log})
        config["learning"] = learning
        student.configuration = config
        flag_modified(student, "configuration")

        old_confidence = float(student.confidence_score or 0.0)
        # Cap below the promotion threshold: learning earns readiness,
        # the training system confers maturity. Never lowers confidence
        # (agents created with a higher starting score keep it).
        student.confidence_score = max(old_confidence, min(_CONFIDENCE_CEILING, old_confidence + boost))
        actual_boost = student.confidence_score - old_confidence

        if commit:
            self.db.commit()

        # Real-time circuit: the hire's confidence just moved (lesson,
        # observation, correction). The trigger path caches maturity +
        # confidence in the GovernanceCache for up to 5 minutes — drop the
        # cached snapshot so the NEXT gated decision sees the updated agent.
        # Best-effort: cache unavailability must never fail the learning.
        try:
            from core.governance_cache import get_governance_cache

            get_governance_cache().invalidate_agent(student.id)
        except Exception as cache_err:
            logger.debug(f"governance cache invalidate skipped: {cache_err}")

        return {
            "status": "ok",
            "source": entry["source"],
            "confidence": student.confidence_score,
            "confidence_boost": round(actual_boost, 4),
            "at_learning_ceiling": student.confidence_score >= _CONFIDENCE_CEILING,
            "note": (
                "Learning ceiling reached — ready for a training session / "
                "graduation exam to advance maturity"
            ) if student.confidence_score >= _CONFIDENCE_CEILING else None,
        }


async def auto_observe(
    workspace_id: str,
    observation_type: str,
    summary: str,
    details: Optional[Dict[str, Any]] = None,
    action_type: Optional[str] = None,
) -> None:
    """Fire-and-forget event hook: opens its own DB session and feeds the
    event to all observing STUDENT agents in the workspace.

    Use from event paths (HITL resolution, workflow completion) via
    ``asyncio.create_task(auto_observe(...))`` — best-effort, never raises
    into the caller's flow.
    """
    try:
        from core.database import SessionLocal

        session = SessionLocal()
        try:
            count = StudentLearningService(session).dispatch_observation_event(
                workspace_id=workspace_id,
                observation_type=observation_type,
                summary=summary,
                details=details,
                action_type=action_type,
            )
            if count:
                logger.info(f"Observation event '{observation_type}' learned by {count} student(s) in {workspace_id}")
        finally:
            session.close()
    except Exception as e:
        logger.debug(f"Auto-observation skipped (non-fatal): {e}")


def deliver_teacher_lesson(
    db: Session,
    agent_id: str,
    lesson: str,
    *,
    topic: Optional[str] = None,
    canvas_id: Optional[str] = None,
    teacher_agent_id: str = "human_supervisor",
    record_session_lesson: bool = True,
    scope: str = "global",
    goal_id: Optional[str] = None,
    decision_options: Optional[Sequence[str]] = None,
    applies_to: Optional[Sequence[str]] = None,
    format_spec: Optional[Dict[str, Any]] = None,
    conditions: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
    workspace_id: Optional[str] = None,
    commit: bool = True,
    provenance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """One human/mentor-delivered lesson → permanent training, at ANY tier.

    This is the composite EVERY teaching surface shares — ``POST
    /api/agents/{id}/teach`` (the canvas Training tab's form, the goal-run
    page's teach box) and the chat teaching channel (``/teach`` in the
    message box, detected teaching cues) — so a lesson means the same thing
    wherever it was taught:

      1. snapshot the canvas the lesson was taught on (recall context),
      2. a STUDENT gets the pedagogy circuit (confidence nudge + mastery
         exposure + filing into an ACTIVE training session),
      3. everyone else gets the status-independent standing journal (a
         graduated hire still learns; lessons survive graduation).

    ``scope="goal"`` + ``goal_id`` records a lesson that is true only while
    working THAT goal (a deal-specific instruction); the default is global
    guidance for all of the agent's work.

    Fault-isolated: returns a service-shaped dict and never raises. The
    ``entry`` is the appended lesson (its ``id`` is the teaching-point
    handle the Training tab and the chat confirmation chip address).
    """
    result: Dict[str, Any] = {
        "status": "agent_not_found",
        "mode": None,
        "agent_name": None,
        "agent_status": None,
        "entry": None,
        "confidence": None,
        "data": {},
    }
    try:
        agent = db.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id).first()
    except Exception as e:  # noqa: BLE001 — a lookup failure must not 500 the chat turn
        logger.debug(f"teacher-lesson agent lookup skipped for {agent_id}: {e}")
        return result
    if agent is None:
        return result

    text = str(lesson or "").strip()
    result["agent_name"] = agent.name
    result["agent_status"] = agent.status
    if not text:
        return {**result, "status": "empty"}

    # Dedup must cover BOTH pathways. The standing journal already refused
    # repeated identical lessons, but the STUDENT pedagogy path did not — so
    # teaching the same rule twice stacked two identical entries, and the
    # bounded work-time block rendered the same instruction twice while
    # spending a lesson slot. Checked here, before either write, so every
    # teaching surface (the /teach form, the chat channel, mentor lessons)
    # behaves alike.
    #
    # Scope-aware: a lesson already known GLOBALLY covers a goal-scoped
    # request (global applies everywhere), and a lesson already scoped to
    # THIS goal covers a repeat of it — but the same words taught against a
    # DIFFERENT goal is genuinely new guidance and must be allowed.
    try:
        already_taught = _has_covering_lesson(db, agent_id, text, scope, goal_id)
    except Exception:  # noqa: BLE001 — a read failure must not block a teach
        already_taught = False
    if already_taught:
        return {**result, "status": "duplicate"}

    canvas_context = build_canvas_context(db, canvas_id)

    # STUDENT fast path: the pedagogy circuit (confidence + mastery).
    student_result = StudentLearningService(db).learn_from_teacher(
        student_agent_id=agent_id,
        teacher_agent_id=teacher_agent_id,
        lesson=text,
        topic=topic,
        canvas_context=canvas_context,
        scope=scope,
        goal_id=goal_id,
        decision_options=decision_options,
        applies_to=applies_to,
        format_spec=format_spec,
        conditions=conditions,
        context=context,
        workspace_id=workspace_id,
        commit=commit,
        provenance=provenance,
    )
    if student_result.get("status") == "ok":
        entry = None
        try:
            newest = get_agent_lessons(db, agent_id, goal_id=goal_id, limit=1)
            entry = newest[0] if newest else None
        except Exception as e:  # noqa: BLE001
            logger.debug(f"teacher-lesson entry read skipped for {agent_id}: {e}")

        if record_session_lesson and commit:
            # A lesson taught while a training session is ACTIVE also lands in
            # that session's guidance record (best-effort — the journal and
            # confidence above are the contract).
            try:
                from core.student_training_service import StudentTrainingService

                StudentTrainingService(db).record_session_lesson(
                    agent_id=agent_id, lesson=text, topic=topic,
                )
            except Exception as session_lesson_err:  # noqa: BLE001
                logger.debug(f"session lesson record skipped: {session_lesson_err}")

        return {
            **result,
            "status": "ok",
            "mode": "student",
            "entry": entry,
            "confidence": student_result.get("confidence"),
            "data": dict(student_result),
        }

    # Standing-guidance path: the same status-independent journal the canvas
    # correction and chat-feedback circuits use.
    entry = journal_standing_lesson_entry(
        db, str(agent.id), text,
        source="teacher",
        topic=topic,
        teacher_agent_id=teacher_agent_id,
        canvas_context=canvas_context,
        scope=scope,
        goal_id=goal_id,
        decision_options=decision_options,
        applies_to=applies_to,
        format_spec=format_spec,
        conditions=conditions,
        context=context,
        workspace_id=workspace_id,
        commit=commit,
        provenance=provenance,
    )
    if entry is not None:
        return {
            **result,
            "status": "ok",
            "mode": "standing_guidance",
            "entry": entry,
            "data": {"status": "ok", "mode": "standing_guidance",
                     "agent_status": agent.status},
        }

    # Nothing was appended: either the agent already carries this exact lesson
    # (dedup) or the journal failed. Distinguish so the UI can be honest.
    try:
        duplicate = _has_covering_lesson(db, agent_id, text, scope, goal_id)
    except Exception:  # noqa: BLE001
        duplicate = False
    return {**result, "status": "duplicate" if duplicate else "journal_failed"}


def _has_covering_lesson(
    db: Session,
    agent_id: str,
    text: str,
    scope: str,
    goal_id: Optional[str],
) -> bool:
    """True when this exact rule is ALREADY known at least as broadly.

    A global lesson covers every scope (it applies everywhere), and a lesson
    scoped to the same goal covers a repeat of itself. The same words scoped
    to a DIFFERENT goal is new guidance, not a duplicate — so coaching goal A
    never blocks coaching goal B with the same phrasing. Checks the raw
    journal (``_permanent_lessons``), because ``get_agent_lessons`` hides
    other goals' lessons from work-time callers."""
    want_goal = str(goal_id or "")
    for entry in _permanent_lessons(db, agent_id):
        if _lesson_text(entry) != text:
            continue
        if entry.get("scope") != "goal":
            return True  # already global — covers every scope
        if scope == "goal" and str(entry.get("goal_id") or "") == want_goal:
            return True
    return False


# ─────────────────────────────────────────────────────────────────────────
# Correction distillation: supervisor fixes the draft ON the canvas → the
# hire learns a REAL rule immediately, no send required (live 2026-09-04:
# the hire only visibly advanced when an email was sent+approved, because
# canvas corrections journaled a raw JSON dump as the "lesson" — unreadable
# at work time and in the Training panel, so the promised "fix it here and
# I'll learn" never landed until the send circuit fired).
# ─────────────────────────────────────────────────────────────────────────

_FALLBACK_CORRECTION_PREFIX = (
    "Supervisor corrected my work — follow the corrected "
    "version's content and style:"
)


class CorrectionLesson(BaseModel):
    """Structured output of the correction-distillation call."""
    teachable: bool = True
    lesson: str = ""


def _correction_llm(*, db=None, workspace_id=None, tenant_id=None):
    """Use only the current original correction's explicit provider scope."""
    if not workspace_id or not tenant_id:
        return None
    try:
        from core.llm_service import LLMService
        service=LLMService(db=db,workspace_id=workspace_id,tenant_id=tenant_id)
        if getattr(service._get_handler(),'clients',None):
            return service
    except Exception:
        pass
    return None


def raw_correction_gist(corrected_action: Any) -> str:
    """The legacy fallback lesson text — the corrected payload serialized.
    Kept byte-compatible with the pre-distillation journal so the no-LLM
    path behaves exactly as before."""
    gist = corrected_action if isinstance(corrected_action, str) else json.dumps(corrected_action, default=str)
    return f"{_FALLBACK_CORRECTION_PREFIX} {gist[:400]}"


async def distill_and_journal_correction(
    agent_id: str, original_content: Any, corrected_content: Any,
    canvas_id: Optional[str] = None, canvas_type: Optional[str] = None,
    canvas_title: Optional[str] = None, *, operation_id=None, user_id=None,
    db_factory=None, allow_model=True,
) -> Dict[str, Any]:
    """Reconcile a sealed original; raw material alone grants no dispatch."""
    if not operation_id or not user_id or db_factory is None:
        return {'status':'refused','reason':'ORIGINAL_OPERATION_REQUIRED'}
    from core.canvas_correction_followthrough import run
    return await run(user_id=user_id,operation_id=operation_id,
        db_factory=db_factory,allow_model=allow_model,expected_agent_id=agent_id,expected_canvas_id=canvas_id)


async def _distill_with_llm(
    llm: Any,
    original_content: Any,
    corrected_content: Any,
    canvas_type: Optional[str],
    canvas_title: Optional[str],
    *, user_id: Optional[str] = None, agent_id: Optional[str] = None,
) -> tuple:
    """One cheap structured call: BEFORE → AFTER diff ⇒ one imperative rule.
    Returns (outcome, lesson_text): ("distilled", rule) when the diff taught
    something, ("unteachable", None) when BEFORE and AFTER mean the same
    thing, ("unavailable", None) when the LLM returned nothing usable."""
    def _brief(value: Any, limit: int = 1500) -> str:
        text = value if isinstance(value, str) else json.dumps(value, default=str)
        return text[:limit]

    prompt = (
        "A supervisor just corrected a draft an AI assistant produced. "
        "Distill WHAT CHANGED into ONE short, imperative lesson the "
        "assistant must follow from now on. Judge only the difference "
        "between BEFORE and AFTER — do not invent rules about parts that "
        "are identical. Good lessons name the concrete rule: \"Always CC "
        "vipul@ and chandrakant@ on customer quote emails\", \"Use the "
        "exact list price, never a rounded figure\". Most corrections ARE "
        "teachable; return teachable=false ONLY when AFTER means the same "
        "thing as BEFORE (pure formatting, reordering, or a no-op).\n\n"
        f"Canvas type: {canvas_type or 'generic'}"
        + (f" ({canvas_title})" if canvas_title else "") + "\n\n"
        f"BEFORE (assistant's draft):\n{_brief(original_content)}\n\n"
        f"AFTER (supervisor's correction):\n{_brief(corrected_content)}\n\n"
        "Return the lesson (one sentence, at most 200 characters, "
        "imperative voice, from the assistant's perspective: \"Always …\", "
        "\"Never …\")."
    )
    attribution={key:value for key,value in (("user_id",user_id),("agent_id",agent_id)) if value is not None}
    plan = await llm.generate_structured_response(
        prompt=prompt,
        response_model=CorrectionLesson,
        system_instruction="You return only the requested JSON object.",
        temperature=0.0,
        **attribution,
    )
    if plan is None:
        return "unavailable", None
    if not getattr(plan, "teachable", True):
        return "unteachable", None
    lesson = (getattr(plan, "lesson", "") or "").strip()
    if not lesson:
        return "unavailable", None
    return "distilled", lesson

