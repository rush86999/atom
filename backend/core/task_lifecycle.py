"""Durable task lifecycle — Step 0/1 owner module (TASK_LIFECYCLE_SCHEMA v1).

A conversation UPDATES a persisted task instead of reconstructing it from
the transcript every turn. This module owns the three versioned schemas
(task revision, operation, delivery) and persists them through
GoalRunService rows — no second goal engine, no new framework.

Domain-independent by contract (04_CONTRACTS): entities, fields, and
values are opaque labels here. No business vocabulary lives in this file.

Storage (no migration): the task record rides
``GoalRun.parameters["task_lifecycle"]`` as
``{"task_revision": {...}, "operations": [...]}`` plus a
``conversation_id`` binding. Every revision and operation change is also
appended to the run's ``decision_log`` (append-only audit). Dicts are
always rebuilt before assignment — in-place mutation of JSON column
members is invisible to SQLAlchemy.
"""
from __future__ import annotations

import copy
import functools
import json
import logging
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from core.mentor_research import (
    EVIDENCE_ACTOR_MAX_CHARS as _RESEARCH_EVIDENCE_ACTOR_MAX_CHARS,
    MAX_EVIDENCE_BYTES as _RESEARCH_EVIDENCE_MAX_BYTES,
    encoded_evidence_bytes as _encoded_evidence_bytes,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# Same-process mutation lock (reentrant): every read-compute-persist
# sequence below holds it, so overlapping turns in one process cannot
# interleave a find-or-create or a revision bump into a lost update or
# a duplicate task. Cross-WORKER races need durable arbitration (row
# versioning or a workflow engine — explicitly Temporal territory in
# the work order's framework decision, not emulated here).
_MUTATION_LOCK = threading.RLock()


def _guarded(fn):
    """Hold the mutation lock for the whole read-compute-persist call."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _MUTATION_LOCK:
            return fn(*args, **kwargs)
    return wrapper


def _lock_dir() -> str:
    import tempfile

    return os.getenv("ATOM_TASK_LOCK_DIR") or os.path.join(
        tempfile.gettempdir(), "atom-task-locks")


@contextmanager
def _creation_guard(timeout_seconds: float = 30.0):
    """Cross-process mutual exclusion for find-or-create sequences.

    The version-counter CAS protects mutations of an EXISTING task, but
    creation itself (find → absent → create) can race across processes
    into duplicate tasks. This file lock serializes exactly that window.
    Platforms without ``fcntl`` fall back to no locking (documented,
    same-process safety still holds via ``_MUTATION_LOCK``). Always
    acquired INSIDE ``_MUTATION_LOCK`` (helpers are ``@_guarded``) so
    lock ordering is consistent everywhere.
    """
    try:
        import fcntl
    except ImportError:
        yield
        return
    os.makedirs(_lock_dir(), exist_ok=True)
    path = os.path.join(_lock_dir(), "creation.lock")
    with open(path, "a+b") as handle:
        deadline = time.monotonic() + max(1.0, timeout_seconds)
        while True:
            try:
                fcntl.flock(handle.fileno(),
                            fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TaskLifecycleConcurrencyError(
                        "task creation lock timeout")
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass

TRANSITION_KINDS = (
    "revise_fields",
    "change_presentation",
    "research_and_present",
    "revise_objective",
    "authorize_execute",
    "attach_evidence",
    "record_unresolved",
    "cancel",
)

# ---------------------------------------------------------------------------
# Job-work ledger (2026-10-04 reviewer assignment). Two records the reply
# leg may NOT invent, because the 2026-10-04 starvation incident showed a
# model narrating "unverifiable" about a lookup that never dispatched:
#
# - EXECUTION FACTS: what the execution path observed about a planned
#   lookup — invoked (did it run at all), outcome, served basis, failure
#   stage. Two-dimensional by design: a successful saved-copy read is
#   not a failed refresh, and a lookup that never dispatched is not a
#   lookup that ran and missed.
# - UNRESOLVED QUESTIONS: the durable open-work set. An entry names the
#   item, the question, the evidence behind it, the next action OR the
#   decision owner, and its status. Resolved entries stop resurfacing.
#
# Item MATCH status (single/multiple/none) is a different dimension from
# every one of these and never substitutes for them: a found item can
# still carry an open freshness question, and a saved-copy read settles
# nothing about the live source.
# ---------------------------------------------------------------------------

#: Did the planned lookup run, and what came back. ``not_dispatched`` is
#: distinct from ``read_failed``: starvation (empty planner pool, declined
#: dispatch) and dispatch-then-failure are different facts with different
#: recoveries — the incident class this vocabulary exists to separate.
EXEC_OUTCOMES = (
    "read_succeeded",   # file read dispatched and returned content
    "read_failed",      # dispatched; no content came back
    "not_dispatched",   # never ran (pool starved / planner declined)
    "search_succeeded", # non-file lookup (mailbox, store) returned hits
    "search_failed",    # non-file lookup ran and failed
    # Round 36 reviewer corrections — these must persist verbatim, not be
    # rewritten to read_failed: a text-only return is not "no content" (the
    # executor DID return; it returned no structured receipt), and a valid
    # empty search is a bounded absence, not a failure. Both leave item
    # COVERAGE as the separate open question.
    "search_returned_no_receipt",  # dispatched; prose came back, no receipt
    "read_returned_no_receipt",    # dispatched; prose came back, no receipt
    "search_succeeded_empty",      # valid empty search: bounded absence
    # Owner directive 2026-10-15 (item 1): a read that COMPLETED over its
    # explicit scope with zero matches is a bounded absence — a delivered
    # empty result, distinct from a failed read and from a receipt-less
    # one. Zero findings alone proves none of the three.
    "read_succeeded_empty",        # valid empty read: bounded absence
    # Round 66's calculate lane executes deterministically and its result
    # rides the operation record — a real outcome, verbatim, not to be
    # clamped to read_failed (which misrecorded every calculation as a
    # failure and downgraded completed calculations to unconfirmed).
    "calculated",
)

#: Which basis served a SUCCESSFUL read — independent of outcome, because
#: the reviewer's correction is exactly that these must not collapse:
#: "read_succeeded on the saved copy" and "refresh_failed" are both true
#: on the same turn, and only the pair tells the truth.
EXEC_SERVED_BASES = ("saved_copy", "refreshed", "live", "none")

#: Open-question kinds. ``business_decision`` is settleable only by the
#: owner (which row is the right one; whether an offer applies) — it is
#: SURFACED, never auto-executed. ``verification`` and
#: ``missing_evidence`` carry agent-runnable next actions and may be
#: selected for continuation within the attempt budget.
UNRESOLVED_KINDS = ("business_decision", "verification", "missing_evidence", "external_research")
UNRESOLVED_STATUSES = ("open", "resolved")

#: How many times continuation may act on one open question before it is
#: reported as exhausted instead of retried (bounded attempts: an open
#: question must not become an infinite retry loop).
UNRESOLVED_ATTEMPT_CAP = 3

OPERATION_TYPES = (
    "retrieve",
    "edit",
    "outbound",
    "present",
    "stop",
    # Round 66 (taught pricing): a deterministic calculation over
    # evidence-backed inputs — read-class (it mutates no external
    # system; its result rides the operation record).
    "calculate",
)

OPERATION_STATUSES = (
    "pending", "running", "waiting", "awaiting_approval", "approved",
    "applied", "failed", "cancelled", "superseded", "conflict", "rejected",
    "uncertain",
)
# ``uncertain`` is the honest terminal state for an operation whose worker
# was CONFIRMED lost: the effect may or may not have happened, and the
# system does not know which. It deliberately has no path back to
# ``pending`` — a retry must be a new operation reconciled against
# evidence, because silently re-running an edit whose mutation may
# already have landed is exactly the duplicate this whole mechanism
# exists to prevent.
OPERATION_TRANSITIONS: Dict[str, set] = {
    "pending": {"running", "awaiting_approval", "cancelled", "superseded"},
    "running": {"waiting", "awaiting_approval", "applied", "conflict",
                "failed", "cancelled", "superseded", "uncertain"},
    "uncertain": {"applied", "failed", "cancelled", "superseded",
                  "conflict", "rejected"},
    "waiting": {"running", "failed", "cancelled", "superseded"},
    "awaiting_approval": {"approved", "rejected", "cancelled", "superseded"},
    "approved": {"running", "awaiting_approval", "cancelled", "superseded",
                 "failed"},
    "rejected": {"cancelled", "superseded"},
    "applied": set(),
    "conflict": set(),
    "failed": set(),
    "cancelled": set(),
    "superseded": set(),
}

_PRESENTATION_STYLES = ("default", "compact", "table")

_LIFECYCLE_KEY = "task_lifecycle"

# Private sentinel for ``attach_operation_field``'s conditional-write
# precondition. It is distinct from ``None``: an omitted expected_value
# means "the field must be ABSENT", while an explicit None means "the
# field must be PRESENT and None".
_ABSENT = object()


class TaskLifecycleError(ValueError):
    """Raised on unknown transitions or illegal operation status changes."""


class TaskLifecycleConcurrencyError(TaskLifecycleError):
    """A concurrent writer changed the task between read and write and
    retries were exhausted. The caller must re-read and decide again —
    never silently overwrite."""


class QuestionResearchEvidenceError(TaskLifecycleError):
    """Question research evidence failed server-side normalization."""


class QuestionResearchEvidenceTooLarge(QuestionResearchEvidenceError):
    """Encoded question research evidence exceeds the 16 KiB envelope."""


_CAS_RETRIES = 5


def _contract_version() -> int:
    try:
        from core.task_outcome_contract import CONTRACT_VERSION
        return int(CONTRACT_VERSION)
    except Exception:
        return 0


def _bounded_text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _json_safe(value: Any, *, depth: int = 0) -> Any:
    """Make a diagnostic payload JSON-safe without losing its shape.

    The operation record is persisted as JSON: a money-typed binding's
    ``parsed.value`` is a Decimal (typed_fields.parse_typed), and the
    store's serializer rejects it — the attach failed with
    'Object of type Decimal is not JSON serializable' and the typed
    findings were silently lost. Decimals become floats (numbers stay
    numbers for the drafting adapter); everything else passes through
    bounded."""
    if depth > 3:
        return "…"
    if isinstance(value, dict):
        return {str(k)[:40]: _json_safe(v, depth=depth + 1)
                for k, v in list(value.items())[:20]}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v, depth=depth + 1) for v in list(value)[:12]]
    if isinstance(value, Decimal):
        return float(value)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)[:200]


def _bounded_nested(value: Any, *, depth: int = 0,
                    max_depth: int = 3) -> Any:
    """Bound a nested diagnostic payload without minting a log dump.

    Lists keep at most 12 entries, dicts at most 20 keys, strings 200
    chars, and nesting stops at ``max_depth``. Anything cut is cut — this
    helper does not try to summarize, because a summary would be a
    claim the record cannot support."""
    if depth > max_depth:
        return "…"
    if isinstance(value, dict):
        return {
            str(k)[:40]: _bounded_nested(v, depth=depth + 1,
                                         max_depth=max_depth)
            for k, v in list(value.items())[:20]}
    if isinstance(value, (list, tuple)):
        return [_bounded_nested(v, depth=depth + 1, max_depth=max_depth)
                for v in list(value)[:12]]
    if isinstance(value, str):
        return value[:200]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)[:200]


def new_task_revision(
    *,
    objective_text: str,
    entities: Optional[List[Dict[str, Any]]] = None,
    requested_fields: Optional[List[str]] = None,
    source_requirements: Optional[Dict[str, Any]] = None,
    output_preferences: Optional[Dict[str, Any]] = None,
    authorized_actions: Optional[List[str]] = None,
    completion_criteria: Optional[List[Dict[str, Any]]] = None,
    provenance: Optional[Dict[str, Any]] = None,
    initial_questions: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Create revision 1 of a task. Never fabricates: empty objective text
    is rejected rather than defaulted."""
    if not str(objective_text or "").strip():
        raise TaskLifecycleError("objective_text is required")
    style = (output_preferences or {}).get("style") or "default"
    if style not in _PRESENTATION_STYLES:
        style = "default"
    return {
        "schema_version": SCHEMA_VERSION,
        "objective_id": str(uuid.uuid4()),
        "revision": 1,
        "supersedes_revision": None,
        "goal_text": _bounded_text(objective_text, 4000),
        "entities": [dict(e) for e in (entities or [])],
        "requested_fields": list(requested_fields or []),
        "source_requirements": copy.deepcopy(source_requirements or {}),
        "output_preferences": {
            "style": style,
            "field": (output_preferences or {}).get("field"),
        },
        "authorized_actions": list(authorized_actions or []),
        "completion_criteria": copy.deepcopy(completion_criteria or []),
        "clarifications": [],
        "unresolved": normalize_initial_questions(initial_questions or []),
        "evidence": [],
        "new_attempt_required": False,
        "provenance": copy.deepcopy(provenance or {}),
    }


def apply_transition(
    task: Dict[str, Any],
    transition: Dict[str, Any],
    operations: Optional[List[Dict[str, Any]]] = None,
) -> tuple:
    """Apply one structured transition; returns ``(new_task, operations)``.

    The transition is explicit structured input (kind + payload) resolved
    upstream — this function interprets no free text. Inputs are never
    mutated; the new revision carries ``supersedes_revision`` lineage.
    """
    if not isinstance(task, dict) or not isinstance(transition, dict):
        raise TaskLifecycleError("task and transition must be dicts")
    kind = transition.get("kind")
    if kind not in TRANSITION_KINDS:
        raise TaskLifecycleError(f"unknown transition kind '{kind}'")
    new_task = copy.deepcopy(task)
    new_task["revision"] = int(task.get("revision") or 0) + 1
    new_task["supersedes_revision"] = task.get("revision")
    ops = [copy.deepcopy(o) for o in (operations or [])]

    if kind == "revise_fields":
        fields = transition.get("requested_fields")
        if fields is not None:
            new_task["requested_fields"] = list(fields)
        # Evidence is retained; the next read re-selects from it.
        new_task["new_attempt_required"] = False
    elif kind == "change_presentation":
        prefs = transition.get("output_preferences") or {}
        style = prefs.get("style") or "default"
        new_task["output_preferences"] = {
            "style": style if style in _PRESENTATION_STYLES else "default",
            "field": prefs.get("field"),
        }
        new_task["new_attempt_required"] = False
    elif kind == "research_and_present":
        prefs = transition.get("output_preferences") or {}
        style = prefs.get("style") or "default"
        new_task["output_preferences"] = {
            "style": style if style in _PRESENTATION_STYLES else "default",
            "field": prefs.get("field"),
        }
        new_task["new_attempt_required"] = True
    elif kind == "revise_objective":
        removed = set(transition.get("removed_entity_ids") or [])
        # OBJECTIVE BACKFILL (round 39): a task created by a denied edit
        # lane has no objective_text; the shell backfill's revise carries
        # the authorized ask — write it, not just the entities. A genuine
        # shell may also lack the schema-required goal_text; seed that from
        # the same material objective without overwriting a real one.
        if transition.get("objective_text"):
            objective_text = str(transition["objective_text"])[:500]
            new_task["objective_text"] = objective_text
            if not str(new_task.get("goal_text") or "").strip():
                new_task["goal_text"] = objective_text
        if "entities" in transition:
            new_task["entities"] = [dict(e) for e in transition["entities"]]
        if "requested_fields" in transition:
            new_task["requested_fields"] = list(
                transition["requested_fields"] or [])
        # Invalidate evidence bound to removed entities; the rest is reused.
        live_ids = {str(e.get("id")) for e in new_task["entities"]}
        invalidated = []
        kept = []
        for ev in new_task.get("evidence") or []:
            bound = {str(i) for i in (ev.get("entity_ids") or [])}
            if bound & removed or (bound and not (bound & live_ids)):
                invalidated.append(ev.get("evidence_id"))
            else:
                kept.append(ev)
        new_task["evidence"] = kept
        new_task["invalidated_evidence_ids"] = invalidated
        new_task["new_attempt_required"] = bool(invalidated)
    elif kind == "authorize_execute":
        if transition.get("authorized_actions") is not None:
            new_task["authorized_actions"] = list(
                transition["authorized_actions"] or [])
        new_task["authorization"] = transition.get("approval") or "authorized"
        if transition.get("provenance") is not None:
            new_task["provenance"] = copy.deepcopy(
                transition["provenance"])
        new_task["new_attempt_required"] = False
    elif kind == "attach_evidence":
        # Evidence arrival is a task change: the new revision carries the
        # accumulated evidence list. Later revise_objective transitions
        # invalidate against exactly this list.
        evidence = transition.get("evidence") or {}
        if evidence.get("evidence_id"):
            new_task["evidence"] = list(new_task.get("evidence") or []) + [
                copy.deepcopy(evidence)]
        new_task["new_attempt_required"] = False
    elif kind == "record_unresolved":
        # JOB-WORK LEDGER: questions are appended (validated, never
        # guessed); resolutions and attempt increments settle OPEN
        # entries in place — a resolved question keeps its text for
        # audit but never resurfaces in the open set again.
        existing = list(new_task.get("unresolved") or [])
        fresh_questions = []
        for q in (transition.get("questions") or []):
            if isinstance(q, dict):
                fresh_questions.append(_normalize_question(
                    q, operation=transition.get("source_operation")))
        if fresh_questions:
            existing = existing + fresh_questions
        for r in (transition.get("resolutions") or []):
            if not isinstance(r, dict):
                continue
            resolution = _bounded_text(r.get("resolution"), 400)
            if not resolution:
                continue
            for index, entry in enumerate(existing):
                if (entry.get("status") == "open"
                        and entry.get("question_id") == r.get(
                            "question_id")):
                    settled = dict(entry)
                    settled.update({
                        "status": "resolved",
                        "resolved_at": _utc_now_iso(),
                        "resolution": resolution,
                        "resolution_value": (
                            _bounded_text(r.get("value"), 400) or resolution),
                    })
                    existing[index] = settled
        for cl in (transition.get("claims") or []):
            if not isinstance(cl, dict):
                continue
            for index, entry in enumerate(existing):
                if (entry.get("status") == "open"
                        and entry.get("question_id") == cl.get(
                            "question_id")):
                    merged = dict(entry)
                    merged["exec_claim"] = {
                        "by": _bounded_text(cl.get("by"), 60),
                        "at": str(cl.get("at") or ""),
                        # LEASE EXPIRY PERSISTED (owner order
                        # 2026-10-11, F3): the claim's own ttl rides
                        # the record so acquisition, renewal,
                        # execution and settlement all read the same
                        # lease.
                        "ttl": (float(cl["ttl"])
                                if cl.get("ttl") is not None else None),
                    }
                    existing[index] = merged
        if transition.get("budget_migration"):
            # Durable one-time marker IN THE TASK REVISION (get_task
            # surfaces task_revision; decision_log is NOT surfaced there —
            # a marker read from it never landed, and the migration would
            # have re-applied on every settle).
            new_task["attempt_budget_migrated"] = _utc_now_iso()
        if transition.get("row_successor_migration"):
            new_task["row_successor_migrated"] = _utc_now_iso()
        for bump in (transition.get("attempts") or []):
            if not isinstance(bump, dict):
                continue
            for index, entry in enumerate(existing):
                if (entry.get("status") == "open"
                        and entry.get("question_id") == bump.get(
                            "question_id")):
                    counted = dict(entry)
                    # "set" supports the recorded attempt-budget migration
                    # and the material-change reset (round 43): a one-time
                    # reset to a known value via a decision-logged
                    # transition. Absent "set", the default is an increment.
                    counted["attempts"] = (
                        int(bump["set"]) if "set" in bump
                        else int(entry.get("attempts") or 0) + max(
                            1, int(bump.get("increment") or 1)))
                    existing[index] = counted
        new_task["unresolved"] = existing
        new_task["new_attempt_required"] = bool(fresh_questions)
    elif kind == "cancel":
        new_task["authorization"] = "cancelled"
        for op in ops:
            if op.get("status") not in ("applied", "failed", "cancelled",
                                        "superseded", "conflict", "rejected"):
                op["status"] = "cancelled"
        new_task["new_attempt_required"] = False
    new_task["last_transition"] = {
        "kind": kind,
        "requested_change": _bounded_text(
            transition.get("requested_change"), 500),
    }
    return new_task, ops


def _supersede_gap_settlement_operations(
    task: Dict[str, Any],
    operations: List[Dict[str, Any]],
    assignment: Dict[str, Any],
    transition: Optional[Dict[str, Any]],
    *,
    previous_task: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Supersede ONLY a waiting operation backing a question resolved here.

    ``apply_transition`` is a general task API fed by structured callers. A
    free-form/model-supplied transition must never be able to close an
    arbitrary operation. The narrow trust boundary for a gap settlement is:

    - the transition is ``record_unresolved`` and actually resolves a question;
    - the named operation belongs to THIS assignment;
    - its step is one of the steps carrying a question resolved in this same
      transition; and
    - the operation is still ``waiting`` (never an applied/settled effect).

    Only ``mutate_assignment_and_task`` invokes this, after it has the fresh
    assignment and task revision under the same CAS.
    """
    requested = {
        str(item) for item in (transition or {}).get(
            "supersede_operations") or [] if str(item)
    }
    if not requested or (transition or {}).get("kind") != "record_unresolved":
        return operations
    # A requested resolution is not proof that apply_transition settled it.
    # Missing/already-closed questions are ignored by that general function.
    # Require an actual OPEN -> resolved change in this CAS snapshot.
    prior_open = {
        str(q.get("question_id")): q
        for q in (previous_task or {}).get("unresolved") or []
        if isinstance(q, dict) and q.get("status") == "open"
        and str(q.get("question_id") or "")
    }
    settled = {
        str(q.get("question_id")): q
        for q in (task or {}).get("unresolved") or []
        if isinstance(q, dict) and q.get("status") == "resolved"
        and str(q.get("question_id") or "")
    }
    resolved_ids = {
        str(item.get("question_id"))
        for item in (transition or {}).get("resolutions") or []
        if isinstance(item, dict)
        and str(item.get("question_id") or "") in prior_open
        and str(item.get("question_id") or "") in settled
        and settled[str(item["question_id"])].get("resolution_value") == (
            _bounded_text(item.get("value"), 400)
            or _bounded_text(item.get("resolution"), 400))
    }
    if not resolved_ids:
        return operations
    assignment_id = str((assignment or {}).get("assignment_id") or "")
    eligible_steps = {
        str(step.get("step_id") or "")
        for step in (assignment or {}).get("steps") or []
        if isinstance(step, dict)
        and resolved_ids & {
            str(item) for item in (step.get("gap_ids") or [])
            if str(item)
        }
    }
    updated = list(operations)
    for index, op in enumerate(updated):
        if str(op.get("operation_id") or "") not in requested:
            continue
        if str(op.get("assignment_id") or "") != assignment_id:
            continue
        if str(op.get("step_id") or "") not in eligible_steps:
            continue
        # The question's original operation is immutable source identity;
        # another waiting attempt on that step cannot borrow its answer.
        if not any(
            str(prior_open[qid].get("source_operation") or "")
            == str(op.get("operation_id") or "")
            for qid in resolved_ids
        ):
            continue
        if op.get("status") != "waiting":
            continue
        updated[index] = transition_operation(op, "superseded")
    return updated


def new_operation(
    *,
    task: Dict[str, Any],
    op_type: str,
    requested_change: str,
    idempotency_key: Optional[str] = None,
    parent_operation_id: Optional[str] = None,
    binding: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Create one operation bound to a task revision. Retries are new
    operations linked by ``parent_operation_id`` — completed operations
    are never mutated. Mutations (``outbound``) require an idempotency
    key; it is generated when the caller does not supply one.

    ``binding`` is the complete external-effect identity for registry-
    dispatched operations (action, workspace/account, arguments, artifact
    revisions, authorization and prerequisites). Legacy callers omit it and
    keep the original identity.
    """
    if op_type not in OPERATION_TYPES:
        raise TaskLifecycleError(f"unknown operation type '{op_type}'")
    if op_type == "outbound" and not idempotency_key:
        idempotency_key = str(uuid.uuid4())
    normalized_binding = normalize_operation_binding(
        binding,
        workspace_id=task.get("workspace_id"),
        task_revision=task.get("revision"),
    )
    binding_sha256 = operation_binding_sha256(normalized_binding)
    operation = {
        "schema_version": SCHEMA_VERSION,
        "operation_id": str(uuid.uuid4()),
        "objective_id": task.get("objective_id"),
        "objective_revision": task.get("revision"),
        "execution_id": None,
        "operation_type": op_type,
        "requested_change": _bounded_text(requested_change, 500),
        "idempotency_key": idempotency_key,
        "parent_operation_id": parent_operation_id,
        "evidence_revision": None,
        "status": "pending",
        "authorization": "authorized" if op_type != "outbound"
        else "pending_approval",
    }
    if normalized_binding is not None:
        operation["operation_binding"] = normalized_binding
        operation["binding_sha256"] = binding_sha256
    return operation


def transition_operation(
    operation: Dict[str, Any],
    to_status: str,
    *,
    evidence_revision: Optional[str] = None,
    execution_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Move one operation to a new status through the guarded table."""
    to_status = (to_status or "").strip()
    if to_status not in OPERATION_STATUSES:
        raise TaskLifecycleError(f"unknown operation status '{to_status}'")
    current = operation.get("status")
    if to_status not in OPERATION_TRANSITIONS.get(current, set()):
        raise TaskLifecycleError(
            f"illegal operation transition {current} -> {to_status}")
    updated = copy.deepcopy(operation)
    updated["status"] = to_status
    if evidence_revision is not None:
        updated["evidence_revision"] = evidence_revision
    if execution_id is not None:
        updated["execution_id"] = execution_id
    return updated


def new_delivery(
    *,
    execution_id: str,
    operation_ids: List[str],
    message_id: str,
    content_sha256: str,
    finalization_version: str,
    evidence_refs: Optional[List[str]] = None,
    status: str = "persisted_for_delivery",
) -> Dict[str, Any]:
    """Build one delivery record binding execution, operations, the exact
    message row, and the content hash.

    ``status`` distinguishes what the SERVER can prove from what it
    cannot. "persisted_for_delivery" is the only state the server asserts
    on its own authority: the bytes were written and are available.
    "receipt_acknowledged" requires an out-of-band acknowledgement from
    the client, because a server cannot prove a response was received —
    a 200 proves only that the request was handled. "superseded" marks a
    delivery a later re-finalization replaced.
    """
    if not execution_id or not message_id or not content_sha256:
        raise TaskLifecycleError(
            "execution_id, message_id, and content_sha256 are required")
    if status not in DELIVERY_STATUSES:
        raise TaskLifecycleError(f"unknown delivery status '{status}'")
    if status == "receipt_acknowledged":
        # A delivery cannot be born acknowledged: acknowledgement is an
        # event that happens after the bytes are written, and only
        # acknowledge_receipt() may record it, with evidence.
        raise TaskLifecycleError(
            "a delivery is created persisted_for_delivery; receipt "
            "acknowledgement is a later, evidenced event")
    return {
        "schema_version": SCHEMA_VERSION,
        "delivery_id": str(uuid.uuid4()),
        "execution_id": execution_id,
        "operation_ids": list(operation_ids or []),
        "message_id": message_id,
        "content_sha256": content_sha256,
        "finalization_version": finalization_version,
        "evidence_refs": list(evidence_refs or []),
        "status": status,
        "receipt_confirmed": False,
    }


OPERATION_BINDING_VERSION = 1
_OPERATION_BINDING_MAX_BYTES = 32768
_OPERATION_BINDING_KEYS = (
    "action_name",
    "workspace_id",
    "account_id",
    "task_revision",
    "arguments",
    "artifact_refs",
    "authorization_ref",
    "prerequisite_operation_ids",
    "prerequisite_evidence_revisions",
)


def _validate_binding_value(value: Any, *, depth: int = 0) -> None:
    """Accept only deterministic JSON types; reject rather than truncate."""
    # Real provider proposals (lines, tax components and journal entries) are
    # legitimately deeper than a handful of levels. The size and key limits
    # below remain the DoS guards; rejecting depth 7+ made a balanced Books
    # proposal impossible to bind.
    if depth > 24:
        raise TaskLifecycleError("operation binding nesting is too deep")
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, str):
        if len(value) > 8000:
            raise TaskLifecycleError(
                "operation binding string exceeds the 8000 character limit")
        return
    if isinstance(value, list):
        if len(value) > 200:
            raise TaskLifecycleError(
                "operation binding list exceeds 200 entries")
        for item in value:
            _validate_binding_value(item, depth=depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > 100:
            raise TaskLifecycleError(
                "operation binding object exceeds 100 keys")
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip():
                raise TaskLifecycleError(
                    "operation binding keys must be non-empty strings")
            _validate_binding_value(item, depth=depth + 1)
        return
    raise TaskLifecycleError(
        f"unsupported operation binding value type "
        f"{type(value).__name__}")


def normalize_operation_binding(
    binding: Optional[Dict[str, Any]],
    *,
    workspace_id: Optional[str] = None,
    task_revision: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Validate and canonicalize the complete external-effect binding.

    The binding names the registered action, authenticated scope, exact
    arguments, artifact identities and authorization reference. Credentials
    are never accepted here. Existing operations without a binding keep
    their old identity; new operations bind the actual payload.
    """
    if binding is None:
        return None
    if not isinstance(binding, dict):
        raise TaskLifecycleError("operation binding must be a dict")
    unknown = set(binding) - set(_OPERATION_BINDING_KEYS)
    if unknown:
        raise TaskLifecycleError(
            f"unknown operation binding keys: {sorted(unknown)}")
    normalized = {
        "binding_version": OPERATION_BINDING_VERSION,
        "action_name": _bounded_text(binding.get("action_name"), 120),
        "workspace_id": _bounded_text(
            binding.get("workspace_id") or workspace_id, 120),
        "account_id": _bounded_text(binding.get("account_id"), 200),
        "task_revision": (
            int(binding.get("task_revision", task_revision))
            if binding.get("task_revision", task_revision) is not None
            else None),
        "arguments": copy.deepcopy(binding.get("arguments") or {}),
        "artifact_refs": [
            {
                "artifact_id": _bounded_text(item.get("artifact_id"), 200),
                "revision": _bounded_text(item.get("revision"), 120),
                "sha256": _bounded_text(item.get("sha256"), 128),
            }
            for item in (binding.get("artifact_refs") or [])
            if isinstance(item, dict)
        ][:40],
        "authorization_ref": _bounded_text(
            binding.get("authorization_ref"), 200),
        "prerequisite_operation_ids": [
            _bounded_text(item, 120)
            for item in (binding.get("prerequisite_operation_ids") or [])
            if str(item).strip()
        ][:40],
        "prerequisite_evidence_revisions": [
            _bounded_text(item, 120)
            for item in (binding.get(
                "prerequisite_evidence_revisions") or [])
            if str(item).strip()
        ][:40],
    }
    if not normalized["action_name"]:
        raise TaskLifecycleError(
            "operation binding requires the registered action name")
    if not normalized["workspace_id"]:
        raise TaskLifecycleError(
            "operation binding requires the authenticated workspace")
    _validate_binding_value(normalized)
    blob = json.dumps(normalized, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)
    if len(blob.encode("utf-8")) > _OPERATION_BINDING_MAX_BYTES:
        raise TaskLifecycleError(
            "operation binding exceeds the 32 KiB limit")
    return normalized


def operation_binding_sha256(binding: Optional[Dict[str, Any]]) -> Optional[str]:
    if binding is None:
        return None
    import hashlib as _hashlib
    import json as _json

    _validate_binding_value(binding)
    blob = _json.dumps(binding, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=True, default=None)
    return _hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _operation_payload_hash(
    *, op_type: str, requested_change: str,
    parent_operation_id: Optional[str],
    binding_sha256: Optional[str] = None,
) -> str:
    """Canonical hash of what an operation MEANS.

    Legacy operations (no binding) keep the original three-field identity.
    New operations append the complete binding digest, so the same
    idempotency key with a changed recipient/body/attachment conflicts
    instead of replaying.
    """
    import hashlib as _hashlib

    parts = [str(op_type or ""), str(requested_change or ""),
             str(parent_operation_id or "")]
    if binding_sha256:
        parts.append(f"binding:{binding_sha256}")
    blob = "".join(f"{len(part)}:{part}\x1f" for part in parts)
    return _hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _approval_payload_hash(payload: Any) -> str:
    """Stable hash of the actual proposed effect payload.

    The complete validated payload is hashed. Unsupported values are
    rejected rather than stringified, so two different objects cannot share
    an approval digest through ``repr`` or a lossy fallback.
    """
    import hashlib as _hashlib
    import json as _json

    _validate_binding_value(payload)
    blob = _json.dumps(payload or {}, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=True, default=None)
    return _hashlib.sha256(blob.encode("utf-8")).hexdigest()


class TaskApprovalInvalidated(TaskLifecycleError):
    """An approval no longer matches the effect it would authorize."""


def validate_task_revision(task: Dict[str, Any]) -> None:
    for key in ("objective_id", "revision", "goal_text"):
        if task.get(key) in (None, ""):
            raise TaskLifecycleError(f"task_revision missing '{key}'")
    if task.get("schema_version") != SCHEMA_VERSION:
        raise TaskLifecycleError("task_revision schema_version mismatch")


def _question_key(question: Dict[str, Any]) -> Tuple[str, str]:
    """Identity of a question for dedupe: (normalized item, normalized
    text). Item-scoped and job-scoped questions about the same subject
    stay distinct; the same question re-derived by a later read is the
    SAME question, not a new one."""
    item = re.sub(r"\s+", " ", str(question.get("item") or
                                   "").strip().lower())
    text = re.sub(r"\s+", " ", str(question.get("question") or
                                   "").strip().lower())
    return (item, text)


def normalize_initial_questions(questions) -> List[Dict[str, Any]]:
    """Use the ordinary question validator for atomic initial obligations."""
    if not isinstance(questions, (list, tuple)) or len(questions) > 40:
        raise TaskLifecycleError("initial questions must be a bounded list")
    normalized = []
    seen = set()
    for question in questions:
        if not isinstance(question, dict):
            raise TaskLifecycleError("an initial question must be an object")
        entry = _normalize_question(question)
        key = _question_key(entry)
        if key not in seen:
            normalized.append(entry)
            seen.add(key)
    return normalized


def _normalize_question(question: Dict[str, Any],
                        *, operation: Any = None) -> Dict[str, Any]:
    """Validate and bound one unresolved-question entry. Never guesses:
    an unknown kind or empty question text is rejected, an executable
    kind without a next action falls back to its next retrieval hint or
    a generic retry instruction so the missing prerequisite stays
    visible instead of failing the request, and a business decision
    always names the owner as its settler."""
    kind = str(question.get("kind") or "")
    if kind not in UNRESOLVED_KINDS:
        raise TaskLifecycleError(f"unknown unresolved kind '{kind}'")
    text = _bounded_text(question.get("question"), 400)
    if not text.strip():
        raise TaskLifecycleError("an unresolved question requires text")
    next_action = _bounded_text(question.get("next_action"), 400)
    if kind in (
            "verification", "missing_evidence", "external_research"
    ) and not next_action.strip():
        # Preserve an actionable obligation instead of failing the whole
        # request when an adapter omitted the executable action. Prefer an
        # explicit retrieval hint; if neither is supplied, persist a generic
        # retry instruction so the missing prerequisite remains visible.
        next_action = _bounded_text(
            question.get("next_retrieval"), 400
        ) or "Resolve the named missing evidence and retry the step."
    attempts = question.get("attempts")
    try:
        attempts = max(0, int(attempts)) if attempts is not None else 0
    except (TypeError, ValueError):
        attempts = 0
    return {
        "question_id": str(question.get("question_id") or uuid.uuid4()),
        "item": _bounded_text(question.get("item"), 80),
        "question": text,
        "kind": kind,
        "evidence": _bounded_text(question.get("evidence"), 500),
        "next_action": next_action.strip() or None,
        "decision_owner": ("owner" if kind == "business_decision" else None),
        # STRUCTURED INPUTS (round 54): stable action inputs ride the
        # question — workers dispatch from them, never from prose.
        "inputs": (
            dict(question["inputs"])
            if isinstance(question.get("inputs"), dict) else None),
        # DURABLE GAP FACTS (assignment slice). These are optional and
        # generic: a business supplies the concept names and values.
        # ``waiting`` is a sub-state of an OPEN question, so existing
        # open-question selection and completion checks keep working.
        "concept": _bounded_text(question.get("concept"), 120) or None,
        "reason": _bounded_text(question.get("reason"), 500) or None,
        "affected_subjects": [
            _bounded_text(subject, 200)
            for subject in (question.get("affected_subjects") or [])[:40]
            if str(subject).strip()
        ],
        "checked_evidence": [
            _bounded_text(item, 400)
            for item in (question.get("checked_evidence") or [])[:40]
            if str(item).strip()
        ],
        "next_retrieval": (
            _bounded_text(question.get("next_retrieval"), 400) or None),
        "resolver": _bounded_text(question.get("resolver"), 200) or None,
        "step_id": _bounded_text(question.get("step_id"), 80) or None,
        "waiting": _normalize_gap_waiting(question.get("waiting")),
        "status": "open",
        "attempts": attempts,
        "opened_at": _utc_now_iso(),
        "resolved_at": None,
        "resolution": None,
        "source_operation": (
            str(operation)[:64] if operation else None),
    }


_QUESTION_RESEARCH_EVIDENCE_HISTORY_LIMIT = 3
_QUESTION_RESEARCH_EVIDENCE_MAX_BYTES = _RESEARCH_EVIDENCE_MAX_BYTES


def _normalize_question_research_evidence(
    evidence: Any, *, actor_id: str,
) -> Dict[str, Any]:
    """Normalize one explicit research-evidence snapshot on the server.

    The provider supplies an already-normalized contract payload within the
    same encoded 16 KiB envelope. Source URLs are kept verbatim (never
    truncated or rewritten); malformed or oversize fields are rejected, with
    size failures raised as a distinct non-concurrency error. Only contract
    keys are projected and provenance fields are stamped by the server so
    they cannot be spoofed by the caller. This snapshot is stored beside the
    question ledger, never merged into its decision state or its legacy prose
    ``evidence`` field.
    """
    if not isinstance(evidence, dict) or not evidence:
        raise QuestionResearchEvidenceError(
            "question research evidence must be a non-empty object")
    status = evidence.get("status")
    if (not isinstance(status, str)
            or status not in ("sources_found", "no_results", "unavailable")):
        raise QuestionResearchEvidenceError(
            "question research evidence has an invalid status")
    raw_sources = evidence.get("sources")
    if not isinstance(raw_sources, list):
        raise QuestionResearchEvidenceError(
            "question research evidence sources must be a list")
    if len(raw_sources) > 5:
        raise QuestionResearchEvidenceTooLarge(
            "question research evidence supports at most 5 sources")

    def required_source_text(name: str, value: Any, limit: int) -> str:
        if not isinstance(value, str) or not value.strip():
            raise QuestionResearchEvidenceError(
                f"research source {name} must be a non-empty string")
        if len(value) > limit:
            raise QuestionResearchEvidenceTooLarge(
                f"research source {name} exceeds the {limit} character limit")
        return value

    sources = []
    for raw_source in raw_sources:
        if not isinstance(raw_source, dict):
            raise QuestionResearchEvidenceError(
                "each research source must be an object")
        source = {
            "url": required_source_text("url", raw_source.get("url"), 2048),
            "title": required_source_text(
                "title", raw_source.get("title"), 300),
            "publisher_host": required_source_text(
                "publisher_host", raw_source.get("publisher_host"), 253),
            "excerpt": required_source_text(
                "excerpt", raw_source.get("excerpt"), 600),
        }
        published_date = raw_source.get("published_date")
        if published_date is not None:
            if not isinstance(published_date, str):
                raise QuestionResearchEvidenceError(
                    "research source published_date must be a string")
            if len(published_date) > 64:
                raise QuestionResearchEvidenceTooLarge(
                    "research source published_date exceeds the 64 character "
                    "limit")
            if published_date.strip():
                source["published_date"] = published_date
        sources.append(source)

    notice = evidence.get("notice")
    if notice is not None:
        if not isinstance(notice, str):
            raise QuestionResearchEvidenceError(
                "question research evidence notice must be a string")
        if len(notice) > 300:
            raise QuestionResearchEvidenceTooLarge(
                "question research evidence notice exceeds the 300 character "
                "limit")
    normalized = {
        "status": status,
        "sources": sources,
        "notice": notice,
    }
    normalized["evidence_id"] = str(uuid.uuid4())
    normalized["attached_at"] = _utc_now_iso()
    normalized["attached_by"] = _bounded_text(
        actor_id, _RESEARCH_EVIDENCE_ACTOR_MAX_CHARS)
    if _encoded_evidence_bytes(normalized) > _QUESTION_RESEARCH_EVIDENCE_MAX_BYTES:
        raise QuestionResearchEvidenceTooLarge(
            "question research evidence exceeds the 16 KiB limit")
    return normalized


def _normalize_gap_waiting(value: Any) -> Optional[Dict[str, Any]]:
    """Validate the durable waiting/correlation block on a gap.

    States distinguish what the system actually knows: a lookup not yet
    run, one that ran without a match, an unavailable source, expired
    authorization, conflicting values, an unsupported interpretation, and
    a person/external reply being awaited.
    """
    if not isinstance(value, dict) or not value:
        return None
    state = str(value.get("state") or "").strip()
    if state not in (
        "not_searched", "searched_no_match", "source_unavailable",
        "authorization_expired", "conflicting_values",
        "unsupported_interpretation", "waiting_for_person",
        "waiting_for_external", "timer",
    ):
        return None
    return {
        "state": state,
        "party": _bounded_text(value.get("party"), 200) or None,
        "correlation_id": (
            _bounded_text(value.get("correlation_id"), 120) or None),
        "resume_on": (
            _bounded_text(value.get("resume_on"), 40) or None),
        "deadline": _bounded_text(value.get("deadline"), 60) or None,
        "since": _bounded_text(value.get("since"), 60) or None,
        "detail": _bounded_text(value.get("detail"), 500) or None,
    }


def normalize_execution_facts(raw: Any) -> Dict[str, Any]:
    """Clamp caller-supplied execution facts to the closed vocabulary.

    The record may only state what the execution path observed. An
    unknown outcome falls back along the ONE fact that is known —
    whether the lookup was invoked — and the caller's raw wording is
    kept in ``raw_outcome`` so nothing is silently rewritten."""
    raw = raw if isinstance(raw, dict) else {}
    invoked = bool(raw.get("invoked"))
    outcome = str(raw.get("outcome") or "")
    raw_outcome = outcome or None
    if outcome not in EXEC_OUTCOMES:
        outcome = "read_succeeded" if (invoked and outcome == "") else (
            "not_dispatched" if not invoked else "read_failed")
    basis = str(raw.get("served_basis") or "")
    if basis not in EXEC_SERVED_BASES:
        basis = "none"
    items_raw = raw.get("items")
    items = {str(k): str(v) for k, v in (items_raw or {}).items()
             if str(k).strip()} if isinstance(items_raw, dict) else {}
    stage = raw.get("failure_stage")
    freshness = raw.get("freshness_status")
    # A snapshot read is not automatically a freshness obligation. The
    # caller records whether THIS turn actually asked for current/live
    # verification; an uploaded snapshot assessed as-is stays settled.
    freshness_requested = bool(raw.get("freshness_requested"))
    # PLANNING PROVENANCE passthrough (2026-10-04 reviewer correction 2):
    # how the plan came to be — a failure the fallback machinery recovered
    # (repair pass, deterministic rung) is ATTEMPT HISTORY on a successful
    # outcome, never a license to record not_dispatched.
    planning_raw = raw.get("planning")
    planning = None
    if isinstance(planning_raw, dict):
        planning = {
            "source": str(planning_raw.get("source") or "")[:60] or None,
            "recovered": bool(planning_raw.get("recovered")),
        }
    # STRUCTURAL TYPED FINDINGS passthrough (owner directive
    # 2026-10-07): bound field values + source identity survive
    # normalization — the operation record IS the evidence store.
    # JSON-safe: a Decimal parsed value must not fail the record's
    # serializer (the attach error silently dropped the findings).
    findings_raw = raw.get("findings")
    findings = ([_json_safe(f) for f in findings_raw if isinstance(f, dict)]
                if isinstance(findings_raw, list) else None)
    # READ DIAGNOSTICS passthrough (2026-10-09): the per-attempt evidence
    # and the inputs that produced it. They used to be dropped here, so a
    # receipt-less read left only an outcome string and an empty items map
    # (live A9: 10 reads, items:{}, findings:[], no way to tell a wrong
    # row from a wrong sheet from an empty field contract). Observed facts
    # and the attempted inputs are exactly what this record may state.
    ev_raw = raw.get("evidence")
    evidence = ([str(e)[:400] for e in ev_raw[:40]]
                if isinstance(ev_raw, list) else None)
    cand_raw = raw.get("attempted_candidates")
    attempted = ([{k: c.get(k) for k in
                   ("sheet", "row", "identity_column", "identity_cell")}
                  for c in cand_raw[:12] if isinstance(c, dict)]
                 if isinstance(cand_raw, list) else None)
    rf_raw = raw.get("requested_fields")
    requested_fields = ([str(f)[:120] for f in rf_raw[:12]]
                        if isinstance(rf_raw, list) else None)
    idc = raw.get("identity_context")
    # FOUR-LAYER ROW-READ CAPTURE (2026-10-09 owner assignment): a
    # first-failed boundary is a DIFFERENCE BETWEEN LAYERS, so every
    # layer has to be on the record. The CLAIMED layer already rides
    # above (attempted_candidates / requested_fields /
    # identity_context — the dispatch projection). What was missing:
    #   stored   — the question's ``inputs`` dict exactly as persisted,
    #              before any dispatch projection rewrites it;
    #   executor — what the read ACTUALLY received after resolution
    #              (the file the catalog resolved to, the identity
    #              context after entity enrichment, the resolved
    #              FieldSpecs, and the serving copy's identity).
    # The RECEIPT is this whole dict. Bounded like every other
    # diagnostic: the record states observed facts, never a log dump.
    stored_raw = raw.get("stored_inputs")
    stored = None
    if isinstance(stored_raw, list):
        stored = []
        for s in stored_raw[:12]:
            if isinstance(s, dict):
                stored.append({
                    str(k)[:40]: (str(v)[:200] if not isinstance(
                        v, (dict, list)) else _bounded_nested(v))
                    for k, v in list(s.items())[:20]})
    exec_raw = raw.get("executor_inputs")
    executor = None
    if isinstance(exec_raw, dict):
        executor = {}
        for k, v in list(exec_raw.items())[:20]:
            key = str(k)[:40]
            if isinstance(v, (dict, list)):
                executor[key] = _bounded_nested(v)
            else:
                executor[key] = str(v)[:200] if v is not None else None
    # INVENTORY RECEIPT (owner correction 2026-10-11): an authorized
    # inventory lookup's raw receipt — the stock obligation's
    # settlement evidence. Bounded: items capped, string fields
    # capped. A receipt hash identifies the captured payload; it
    # does NOT prove the inventory remained unchanged (no
    # workbook-style source_version is manufactured).
    # TRUNCATION IS RECORDED (assignment 2026-10-12): a bounded
    # receipt must never masquerade as complete inventory coverage —
    # the record states how many items the source returned and that
    # items beyond the cap are omitted (they are never settled as
    # findings; the stock question stays open instead of claiming
    # coverage).
    _inv_raw = raw.get("inventory_receipt")
    _inv_items_in = ((_inv_raw or {}).get("items") or []
                     if isinstance(_inv_raw, dict) else [])
    _inventory_receipt = (
        {"items": [
            {k: (str(v)[:80] if v is not None else None)
             for k, v in (_it or {}).items() if k in
             ("sku", "item", "availability", "warehouse",
              "quantity", "record_id", "updated_at")}
            for _it in _inv_items_in[:8]],
         "received_count": len(_inv_items_in),
         "truncated": len(_inv_items_in) > 8}
        if isinstance(_inv_raw, dict) else None)
    # STRUCTURED RECORD passthrough (assignment 2026-10-12): the
    # settle arm's structured retrieval record (workbook_read /
    # zoho_inventory payloads) rides on the operation's execution
    # facts, bounded — evidence reconstruction after a fresh reload
    # reads THIS, not the transient plan meta. max_depth=4: the
    # receipt's own item fields (structured → source key → items →
    # item → field) must survive bounding, or the record would state
    # "…" where the receipt data belongs.
    _structured_raw = raw.get("structured")
    _structured_facts = (_bounded_nested(_structured_raw, max_depth=4)
                         if isinstance(_structured_raw, dict) else None)
    return {
        "invoked": invoked,
        "outcome": outcome,
        "served_basis": basis,
        "failure_stage": str(stage)[:80] if stage else None,
        "freshness_status": str(freshness)[:40] if freshness else None,
        "freshness_requested": freshness_requested,
        # SOURCE VERSION (owner work order 2026-10-10): the workbook
        # revision (content_hash / evidence_revision) this read served
        # from — the identity finding_reuse_status compares at reuse.
        # Execution provenance (served_basis) stays separate: reading an
        # ingested copy today does not make its contents current.
        "source_version": (str(raw.get("source_version"))[:80]
                           if raw.get("source_version") else None),
        "inventory_receipt": _inventory_receipt,
        "inventory_error": (str(raw.get("inventory_error"))[:200]
                            if raw.get("inventory_error") else None),
        "structured": _structured_facts,
        "items": items,
        "planning": planning,
        "raw_outcome": raw_outcome,
        "findings": findings,
        "evidence": evidence,
        "attempted_candidates": attempted,
        "requested_fields": requested_fields,
        "identity_context": str(idc)[:200] if idc else None,
        "stored_inputs": stored,
        "executor_inputs": executor,
        "at": _utc_now_iso(),
    }


def validate_operation(operation: Dict[str, Any]) -> None:
    for key in ("operation_id", "objective_id", "operation_type", "status"):
        if operation.get(key) in (None, ""):
            raise TaskLifecycleError(f"operation missing '{key}'")
    if operation.get("schema_version") != SCHEMA_VERSION:
        raise TaskLifecycleError("operation schema_version mismatch")


def _utc_now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _current_worker_fingerprint() -> str:
    """Identify the process that is claiming an operation.

    Used only to tell a CONFIRMED-lost owner from a live one. It is
    deliberately cheap and dependency-free: it always returns something
    identifiable, and a caller that cannot establish that the recorded
    owner is gone must treat the loss as UNCONFIRMED rather than
    guessing.
    """
    try:
        from core.runtime_identity import get_runtime_identity

        identity = get_runtime_identity()
        as_dict = getattr(identity, "as_dict", None)
        if callable(as_dict):
            data = as_dict()
            for key in ("instance_id", "instance", "host_pid", "pid"):
                if data.get(key):
                    return f"{key}:{data[key]}"
    except Exception:
        pass
    import os

    return f"pid:{os.getpid()}"


# Verdicts a caller may reach after inspecting durable evidence. The
# lifecycle never infers an outcome: it records what the caller could
# actually observe.
RECONCILIATION_VERDICTS = ("applied", "not_applied", "insufficient")


class TaskLifecycle:
    """GoalRun-backed persistence for the task record.

    The task revision and operation list live in
    ``GoalRun.parameters["task_lifecycle"]``; every change also appends a
    ``decision_log`` entry (``task_created`` / ``task_revision`` /
    ``operation`` / ``delivery``). One owner, one write path.
    """

    def __init__(self, run_service, goal_service=None):
        import threading
        self.runs = run_service
        self.goals = goal_service
        self._lock = threading.Lock()

    # ------------------------------------------------------------ creation

    def stage_assignment_creation(
        self, db, *, run_id: str, actor_id: str, conversation_id: str,
        objective_text: str, assignment: Dict[str, Any], launch_frame: Dict[str, Any],
    ):
        """Stage one original task/plan in the receipt owner's transaction.

        No commit, rollback, dispatch or new engine. Uses the same task revision,
        assignment validation and GoalRun projection as ordinary creation.
        The caller must bind current authority and commit its receipt atomically.
        """
        from core.models import GoalObjective, GoalRun
        from core.assignment_plan import validate_assignment
        from core.assignment_executor import assignment_run_projection

        validate_assignment(assignment)
        if str(assignment.get("objective") or "").strip() != str(objective_text or "").strip():
            raise TaskLifecycleError("assignment objective mismatch")
        plan = copy.deepcopy(assignment)
        plan["provenance"] = {**dict(plan.get("provenance") or {}),
                              "run_id": run_id, "conversation_id": conversation_id}
        revision = new_task_revision(
            objective_text=objective_text,
            authorized_actions=list(plan.get("authorized_actions") or []),
            completion_criteria=list(plan.get("completion_criteria") or []),
            initial_questions=list(plan.get("initial_questions") or []),
            provenance={**dict(plan.get("provenance") or {}),
                        "assignment_id": plan.get("assignment_id"),
                        "teaching_revision": (plan.get("teaching_snapshot") or {}).get("revision")},
        )
        goal_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "assignment-goal:" + run_id))
        goal = GoalObjective(
            id=goal_id, tenant_id=self.runs.tenant_id, workspace_id=self.runs.workspace_id,
            title=_bounded_text(objective_text, 500).strip(), description="",
            criteria=list(plan.get("completion_criteria") or []), key_results=[],
            metadata_json={}, owner_id=actor_id, source="chat",
        )
        frame = {**launch_frame, "goal_id": goal_id, "assignment_id": plan["assignment_id"]}
        now = _utc_now_iso()
        run = GoalRun(
            id=run_id, goal_id=goal_id, tenant_id=self.runs.tenant_id,
            workspace_id=self.runs.workspace_id, created_by=actor_id,
            agent_id=self.runs.scoped_assignment_agent(
                db, plan["provenance"].get("agent_id")),
            status="active", supervision_mode="shadow",
            plan=assignment_run_projection(plan),
            parameters={"task_lifecycle": {"task_version": 1, "task_revision": revision,
                        "operations": [], "conversation_id": conversation_id, "assignment": plan},
                        "original_assignment_launch": frame},
            decision_log=[{"ts": now, "kind": "task_created", "rationale": _bounded_text(objective_text, 500), "revision": 1},
                          {"ts": now, "kind": "assignment", "rationale": "assignment planned",
                           "assignment_id": plan["assignment_id"], "state": plan["status"],
                           "plan_revision": plan.get("plan_revision")},
                          {"ts": now, "kind": "original_assignment_launch",
                           "operation_id": frame["operation_id"]}],
            material_revision=1,
        )
        db.add(goal)
        db.flush()
        db.add(run)
        db.flush()
        return run

    @_guarded
    def create_task(
        self,
        conversation_id: str,
        objective_text: str,
        *,
        assignment_agent_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Create the objective, the run, and revision 1; bind the
        conversation. Returns ``{"run_id", "task_revision"}``."""
        if not str(conversation_id or "").strip():
            raise TaskLifecycleError("conversation_id is required")
        revision = new_task_revision(objective_text=objective_text, **kwargs)
        goal_id = self._ensure_goal(objective_text, kwargs)
        run = self.runs.create_run(
            goal_id,
            assignment_agent_id=assignment_agent_id,
            plan=[],
            parameters={
                "task_lifecycle": {
                    "task_version": 1,
                    "task_revision": revision,
                    "operations": [],
                    "conversation_id": conversation_id,
                }
            },
        )
        run_id = run["id"]
        self.runs.transition(run_id, "active")
        self.runs.append_decision(run_id, {
            "kind": "task_created",
            "rationale": _bounded_text(objective_text, 500),
            "revision": 1,
        })
        return {"run_id": run_id, "task_revision": revision}

    def _ensure_goal(self, objective_text: str,
                     kwargs: Dict[str, Any]) -> str:
        if self.goals is None:
            raise TaskLifecycleError(
                "goal_service is required to create the objective")
        goal = self.goals.create_goal(
            title=_bounded_text(objective_text, 500),
            description="",
            criteria=list(kwargs.get("completion_criteria") or []),
            source="chat",
        )
        return goal["id"]

    # -------------------------------------------------------------- lookup

    def get_task(self, run_id: str) -> Optional[Dict[str, Any]]:
        """The current task record for a run, or None."""
        run = self.runs.get_run(run_id)
        if not run:
            return None
        lifecycle = (run.get("parameters") or {}).get(_LIFECYCLE_KEY) or {}
        revision = lifecycle.get("task_revision")
        if not revision:
            return None
        record = {
            "run_id": run_id,
            "task_revision": revision,
            "operations": list(lifecycle.get("operations") or []),
            "deliveries": list(lifecycle.get("deliveries") or []),
            "assignment": copy.deepcopy(lifecycle.get("assignment")),
            "conversation_id": lifecycle.get("conversation_id"),
            "run_status": run.get("status"),
            "task_version": lifecycle.get("task_version") or 1,
        }
        log = run.get("decision_log")
        has_launch_marker = isinstance(log, list) and any(
            isinstance(item, dict) and item.get("kind") == "original_assignment_launch"
            for item in log)
        if "original_assignment_launch" in (run.get("parameters") or {}) or has_launch_marker:
            record["_original_launch_required"] = True
        return record

    def find_active_task(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        """Latest non-terminal run bound to a conversation, or None."""
        runs = self.runs.list_runs(include_terminal=False, limit=200)
        candidates = [
            r for r in runs
            if ((r.get("parameters") or {}).get(_LIFECYCLE_KEY) or {}).get(
                "conversation_id") == conversation_id
        ]
        if not candidates:
            return None
        return self.get_task(candidates[0]["id"])

    def find_active_task_for_canvas(
        self, canvas_id: str,
    ) -> Optional[Dict[str, Any]]:
        """The newest non-terminal task whose provenance binds this canvas.

        Cross-session continuation resolves THROUGH the canvas identity
        (2026-10-04 reviewer correction): a fresh session on the owner's
        quotation fork resumes that job — never 'the user's latest
        conversation', which can be an entirely different quotation. A
        task without a canvas binding never matches here."""
        canvas = str(canvas_id or "").strip()
        if not canvas:
            return None
        runs = self.runs.list_runs(include_terminal=False, limit=200)
        for run in runs:
            record = self.get_task(run["id"])
            if record is None:
                continue
            provenance = (record.get("task_revision") or {}).get(
                "provenance") or {}
            if str(provenance.get("canvas_id") or "") == canvas:
                return record
        return None

    def find_canvas_evidence_task(
        self, canvas_id: str,
    ) -> Optional[Dict[str, Any]]:
        """Evidence-only lookup: the newest COMPLETED canvas-bound task.

        ``find_active_task_for_canvas`` searches non-terminal work only,
        so completed research vanished from fresh-session evidence
        resolution (owner direction 2026-10-10). This lookup READS the
        terminal record for its durable findings — it never reactivates
        the job, never grants mutation authority (callers use it to
        build evidence, never to transition), and never falls back to
        the user's latest conversation. Workspace scoping comes from
        the runs store; fork lineage is preserved by matching the
        canvas binding exactly — a fork resolves only a job bound to
        the fork's own id, never the parent's.
        """
        canvas = str(canvas_id or "").strip()
        if not canvas:
            return None
        runs = self.runs.list_runs(
            status="achieved", include_terminal=True, limit=200)
        for run in runs:
            record = self.get_task(run["id"])
            if record is None:
                continue
            provenance = (record.get("task_revision") or {}).get(
                "provenance") or {}
            if str(provenance.get("canvas_id") or "") == canvas:
                return record
        return None

    def find_applicable_task_for_canvas(
        self, canvas_id: str,
    ) -> Optional[Dict[str, Any]]:
        """Newest non-terminal canvas-bound run WITH findings, else the
        newest non-terminal canvas-bound run (owner order 2026-10-11 —
        continuation binding): a newer empty job must not shadow an
        older applicable record. Selection only, never merging: the
        caller executes against the ONE returned record. Exact canvas
        binding + workspace-scoped runs store are the guards (same as
        the finders beside it)."""
        canvas = str(canvas_id or "").strip()
        if not canvas:
            return None
        runs = self.runs.list_runs(include_terminal=False, limit=200)
        fallback: Optional[Dict[str, Any]] = None
        for run in runs:
            record = self.get_task(run["id"])
            if record is None:
                continue
            provenance = (record.get("task_revision") or {}).get(
                "provenance") or {}
            if str(provenance.get("canvas_id") or "") != canvas:
                continue
            if fallback is None:
                fallback = record
            ops = record.get("operations") or []
            for op in ops:
                if not isinstance(op, dict):
                    continue
                findings = ((op.get("execution") or {}).get("findings")
                            or [])
                if any(isinstance(f, dict) for f in findings):
                    return record
        return fallback

    # ------------------------------------------------- atomic mutation
    # Every state change below goes through _mutate: read the fresh
    # record, compute the new lifecycle purely, then apply it with a
    # single conditional UPDATE guarded on the version counter. A lost
    # race retries on fresh state; exhaustion raises instead of
    # silently overwriting. Same-process reentrancy stays safe via
    # the reentrant _MUTATION_LOCK held by @_guarded.

    def _mutate(self, run_id: str, compute, retries: int = _CAS_RETRIES,
                *, expected_wait_revision: Optional[int] = None, before_commit=None):
        """Run compute(record) -> (result, new_lifecycle, decision) and
        commit it iff the version is unchanged. A None lifecycle means
        'nothing to write' (idempotent replay): return the result."""
        last_conflict = None
        for _ in range(max(1, retries)):
            record = self.get_task(run_id)
            if record is None:
                raise TaskLifecycleError(
                    f"no task record on run {run_id}")
            result, new_lifecycle, decision = compute(record)
            if new_lifecycle is None:
                return result
            expected = record.get("task_version") or 1
            lifecycle = dict(new_lifecycle)
            lifecycle["task_version"] = int(expected) + 1
            # Deliveries are an append-only ledger beside the revision and
            # operations; a transition rebuilds those two from `record`, so
            # carry the ledger forward here at the single choke point
            # rather than in every mutation site.
            lifecycle.setdefault("deliveries",
                                 list(record.get("deliveries") or []))
            # The assignment plan is orchestration state beside the task
            # revision and operations. Every transition that rebuilds the
            # lifecycle carries it forward here; a mutation that intends to
            # change it writes the new value explicitly.
            if record.get("assignment") is not None:
                lifecycle.setdefault(
                    "assignment", copy.deepcopy(record.get("assignment")))
            claim = (
                {"expected_wait_revision": expected_wait_revision}
                if expected_wait_revision is not None else {}
            )
            if before_commit is not None:
                claim["before_commit"] = before_commit
            if self._cas_write(run_id, int(expected), lifecycle, decision, **claim):
                return result
            last_conflict = TaskLifecycleConcurrencyError(
                f"concurrent modification of task on run {run_id} "
                f"(expected version {expected})")
        raise last_conflict

    def _cas_write(self, run_id: str, expected_version: int,
                   lifecycle: Dict[str, Any],
                   decision: Optional[Dict[str, Any]], *,
                   before_commit=None,
                   expected_wait_revision: Optional[int] = None) -> bool:
        """Single conditional UPDATE of parameters + decision log.
        Returns True iff exactly one row matched (version unchanged)."""
        from datetime import datetime, timezone

        from sqlalchemy import or_, cast, Text

        from core.models import GoalRun

        factory = None
        try:
            factory = self.runs._sessions()
        except Exception:
            factory = None
        if factory is None:
            from core.database import get_db_session as factory
        workspace_id = getattr(self.runs, "workspace_id", None)
        with factory() as session:
            snapshot = session.query(GoalRun, cast(GoalRun.parameters, Text)).filter(
                GoalRun.id == run_id).first()
            if snapshot is None:
                return False
            row, raw_parameters = snapshot
            log = list(row.decision_log or [])
            entry = {"ts": datetime.now(timezone.utc).isoformat()}
            entry.update(decision or {})
            log.append(entry)
            params = dict(row.parameters or {})
            original_launch = 'original_assignment_launch' in params or any(
                isinstance(item, dict) and item.get('kind') == 'original_assignment_launch'
                for item in log)
            if original_launch:
                from core.assignment_launch_write_service import (
                    original_task_material_matches, original_task_progress_seal)
                # Never bless a peer edit by sealing a successor of corrupted
                # material. Legacy tasks follow their existing path unchanged.
                if not original_task_material_matches(row):
                    return False
                params['original_assignment_progress'] = original_task_progress_seal(
                    run_id, params['original_assignment_launch'], lifecycle)
            params[_LIFECYCLE_KEY] = lifecycle
            version_col = (
                GoalRun.parameters[_LIFECYCLE_KEY][
                    "task_version"].as_integer()
            )
            conditions = [version_col == int(expected_version)]
            if int(expected_version) == 1:
                # Rows predating the counter read as version 1.
                conditions.append(version_col.is_(None))
            filters = [GoalRun.id == run_id, or_(*conditions)]
            if original_launch:
                filters.append(cast(GoalRun.parameters, Text) == raw_parameters)
            if workspace_id:
                filters.append(GoalRun.workspace_id == workspace_id)
            if expected_wait_revision is not None:
                filters.extend((
                    GoalRun.status == "waiting",
                    GoalRun.material_revision == expected_wait_revision,
                    GoalRun.waiting_on.isnot(None),
                ))
            updated = session.query(GoalRun).filter(*filters).update(
                {
                    "parameters": params,
                    "decision_log": log,
                    # Task-lifecycle parameters are binding-material: a held
                    # decision must not execute after the assignment changes.
                    "material_revision": GoalRun.material_revision + 1,
                },
                synchronize_session=False)
            if updated != 1:
                return False
            if before_commit is not None:
                before_commit(session, row)
            session.commit()
            return True

    def bind_question_observation(
        self, run_id, question_id, *, binding, expected_task_version,
        expected_wait_revision, before_commit,
    ):
        """Attach one source binding with its private index in the same commit."""
        def compute(record):
            if record.get("task_version") != expected_task_version:
                raise TaskLifecycleConcurrencyError("Task changed; reload the question")
            revision = copy.deepcopy(record["task_revision"])
            questions = [item for item in revision.get("unresolved", ())
                         if item.get("question_id") == question_id]
            if (len(questions) != 1 or questions[0].get("status") != "open"
                    or questions[0].get("kind") not in ("missing_evidence", "external_research")
                    or revision.get("authorization") == "cancelled"):
                raise TaskLifecycleError("Question is no longer open for external evidence")
            question = questions[0]
            if question.get("verified_source_binding"):
                raise TaskLifecycleError("Question already has a verified source")
            waiting = question.get("waiting")
            correlation = waiting.get("correlation_id") if isinstance(waiting, dict) else None
            if not isinstance(correlation, str) or not correlation:
                raise TaskLifecycleError("Question has no durable wait correlation")
            binding["wait_correlation_id"] = correlation
            question["verified_source_binding"] = copy.deepcopy(binding)
            revision["revision"] += 1
            validate_task_revision(revision)
            updated = {
                "task_revision": revision,
                "operations": record["operations"],
                "conversation_id": record.get("conversation_id"),
                "assignment": record.get("assignment"),
            }
            return None, updated, {"kind": "bind_question_observation",
                                   "question_id": question_id, "binding_id": binding["binding_id"]}

        with self._lock:
            self._mutate(
                run_id, compute, retries=1, expected_wait_revision=expected_wait_revision,
                before_commit=before_commit,
            )

    def attach_question_research_evidence(
        self, run_id: str, question_id: str, *, evidence: Any,
        actor_id: str, expected_task_version: int,
    ) -> Dict[str, Any]:
        """Attach one bounded informational evidence snapshot to an open question.

        Only the question's bounded ``research_evidence`` history changes.
        Status, attempts, inputs, authority, operations, source bindings and
        execution stay untouched, and a stale expected task version is
        rejected without retry.
        """
        actor = str(actor_id or "").strip()
        if not actor:
            raise TaskLifecycleError(
                "question research evidence requires an actor")
        actor = _bounded_text(actor, 200)

        def compute(record):
            if record.get("task_version") != expected_task_version:
                raise TaskLifecycleConcurrencyError(
                    "Task changed; reload the question")
            revision = copy.deepcopy(record["task_revision"])
            unresolved = list(revision.get("unresolved") or [])
            matches = [
                (index, item) for index, item in enumerate(unresolved)
                if isinstance(item, dict)
                and item.get("question_id") == question_id
            ]
            if (len(matches) != 1
                    or matches[0][1].get("status") != "open"
                    or revision.get("authorization")
                    in _TERMINAL_AUTHORIZATION):
                raise TaskLifecycleError("Question is no longer open")
            snapshot = _normalize_question_research_evidence(
                evidence, actor_id=actor)
            index, question = matches[0]
            updated_question = copy.deepcopy(question)
            history = updated_question.get("research_evidence")
            if not isinstance(history, list):
                history = []
            bounded_history = [
                copy.deepcopy(item) for item in history
                if isinstance(item, dict)
            ]
            bounded_history.append(snapshot)
            updated_question["research_evidence"] = bounded_history[
                -_QUESTION_RESEARCH_EVIDENCE_HISTORY_LIMIT:]
            unresolved[index] = updated_question
            revision["unresolved"] = unresolved
            revision["revision"] += 1
            validate_task_revision(revision)
            lifecycle = {
                "task_revision": revision,
                "operations": record["operations"],
                "conversation_id": record.get("conversation_id"),
                "assignment": record.get("assignment"),
            }
            decision = {
                "kind": "question_research_evidence",
                "action": "attach_question_research_evidence",
                "question_id": question_id,
                "actor_id": actor,
                "evidence_id": snapshot["evidence_id"],
            }
            return copy.deepcopy(snapshot), lifecycle, decision

        with self._lock:
            return self._mutate(run_id, compute, retries=1)

    def assign_question_recipient(
        self, run_id: str, question_id: str, *, recipient_id: str,
        actor_id: str, expected_task_version: int,
        recipient_email: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Bind one open question and its inbox record in the same transaction."""
        from urllib.parse import quote

        from core.models import User, UserStatus
        from core.notification_service import _workflow_notification_insert_statement

        with self._lock:
            record = self.get_task(run_id)
            if record is None:
                raise TaskLifecycleError("Assignment not found")
            revision = copy.deepcopy(record["task_revision"])
            question = next((q for q in revision.get("unresolved", [])
                             if q.get("question_id") == question_id), None)
            if (question is None or question.get("status") != "open"
                    or str(revision.get("authorization") or "").lower() == "cancelled"):
                raise TaskLifecycleError("Question is no longer open")

            binding = question.get("recipient_binding")
            if binding:
                if (binding["recipient_id"] == recipient_id
                        and binding["assigned_by"] == actor_id
                        and binding["prior_task_version"] == expected_task_version):
                    return {"status": "already_assigned", **binding}
                raise TaskLifecycleError("Question already has a recipient")

            if record["task_version"] != expected_task_version:
                raise TaskLifecycleConcurrencyError("Task changed; reload the question")
            binding = {
                "recipient_id": recipient_id,
                "assigned_by": actor_id,
                "prior_task_version": expected_task_version,
                "notification_id": str(uuid.uuid4()),
            }
            question["recipient_binding"] = binding
            revision["revision"] += 1
            validate_task_revision(revision)
            lifecycle = {
                "task_version": expected_task_version + 1,
                "task_revision": revision,
                "operations": record["operations"],
                "deliveries": record.get("deliveries") or [],
                "conversation_id": record.get("conversation_id"),
                "assignment": record.get("assignment"),
            }

            def stage_inbox(session, run):
                actor = (session.query(User).filter(User.id == actor_id)
                         .with_for_update().first())
                if (actor is None or run.created_by != actor.id
                        or actor.status != UserStatus.ACTIVE.value
                        or actor.is_active is False
                        or actor.workspace_id != run.workspace_id
                        or actor.tenant_id != run.tenant_id):
                    raise TaskLifecycleError("Assignment owner authority changed")
                statement = _workflow_notification_insert_statement(
                    notification_id=binding["notification_id"],
                    user_id=recipient_id,
                    workspace_id=run.workspace_id,
                    tenant_id=run.tenant_id,
                    title="An assignment needs your answer",
                    message=question["question"],
                    metadata={
                        "notification_type": "assignment_question",
                        "run_id": run_id,
                        "question_id": question_id,
                    },
                    action_url=(f"/assignments?run={quote(run_id, safe='')}"
                                f"&question={quote(question_id, safe='')}"),
                    action_label="Open task",
                    expected_recipient_email=recipient_email,
                    require_current_workspace=True,
                )
                if session.execute(statement).rowcount != 1:
                    raise TaskLifecycleError("Recipient is not active in this workspace")

            decision = {
                "kind": "assign_question_recipient",
                "question_id": question_id,
                **binding,
            }
            if not self._cas_write(
                run_id, expected_task_version, lifecycle, decision,
                before_commit=stage_inbox,
            ):
                raise TaskLifecycleConcurrencyError("Task changed; reload the question")
            return {"status": "assigned", **binding}

    # ----------------------------------------------------------- transitions

    @_guarded
    def apply_transition(
        self,
        run_id: str,
        transition: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Persist a task revision; returns the new revision."""
        def compute(record):
            new_revision, updated_ops = apply_transition(
                record["task_revision"], transition, record["operations"])
            validate_task_revision(new_revision)
            # Rebuild (never in-place mutate JSON column members).
            lifecycle = {
                "task_revision": new_revision,
                "operations": updated_ops,
                "conversation_id": record.get("conversation_id"),
            }
            decision = {
                "kind": "task_revision",
                "rationale": _bounded_text(
                    transition.get("requested_change"), 500),
                "revision": new_revision["revision"],
                "transition": transition.get("kind"),
            }
            return new_revision, lifecycle, decision

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def _claim_operation_key(
        self,
        run_id: str,
        idempotency_key: str,
        payload_sha256: str,
        operation_id: str,
        operation_type: str,
    ) -> Optional[Dict[str, Any]]:
        """Transactionally claim (workspace, run, idempotency_key).

        Returns None when this caller won the claim. When another
        process already holds the key, returns that holder's row so the
        caller can replay the same payload or reject a conflicting one.

        This is the cross-process arbiter: the task JSON alone cannot
        make two racing reservations of one key collapse to one effect,
        because both workers read "absent" before either writes. The
        database constraint is what actually decides.
        """
        from sqlalchemy.exc import IntegrityError

        from core.models import TaskOperationRecord

        factory = None
        try:
            factory = self.runs._sessions()
        except Exception:
            factory = None
        if factory is None:
            from core.database import get_db_session as factory
        workspace_id = getattr(self.runs, "workspace_id", None) or "default"
        tenant_id = getattr(self.runs, "tenant_id", None)
        with factory() as session:
            try:
                session.add(TaskOperationRecord(
                    workspace_id=workspace_id, tenant_id=tenant_id,
                    run_id=run_id, idempotency_key=idempotency_key,
                    payload_sha256=payload_sha256,
                    operation_id=operation_id,
                    operation_type=operation_type, status="pending"))
                session.commit()
                return None
            except IntegrityError:
                session.rollback()
            except Exception:
                session.rollback()
                raise
            existing = (
                session.query(TaskOperationRecord)
                .filter(
                    TaskOperationRecord.workspace_id == workspace_id,
                    TaskOperationRecord.run_id == run_id,
                    TaskOperationRecord.idempotency_key == idempotency_key,
                ).first())
            if existing is None:
                return None
            return {
                "operation_id": existing.operation_id,
                "operation_type": existing.operation_type,
                "idempotency_key": existing.idempotency_key,
                "payload_sha256": existing.payload_sha256,
                "status": existing.status,
            }

    def _adopt_claimed_operation(
        self,
        run_id: str,
        claim: Dict[str, Any],
        op_type: str,
        requested_change: str,
        parent_operation_id: Optional[str],
        binding: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Materialize an operation whose key another process claimed.

        Normally the winner's operation is already in the task JSON and
        this simply returns it. The exception is a winner that crashed
        between claiming the key and writing the JSON: the claim is
        durable, so the operation is written NOW under the claimed id
        rather than minting a second one. A key that is claimed but has
        no operation must never become a new effect.
        """
        def compute(record):
            ops = list(record["operations"])
            for existing in ops:
                if existing.get("operation_id") == claim["operation_id"]:
                    return copy.deepcopy(existing), None, None
            operation = new_operation(
                task=record["task_revision"], op_type=op_type,
                requested_change=requested_change,
                idempotency_key=claim.get("idempotency_key"),
                parent_operation_id=parent_operation_id,
                binding=binding)
            operation["operation_id"] = claim["operation_id"]
            validate_operation(operation)
            lifecycle = {
                "task_revision": record["task_revision"],
                "operations": ops + [operation],
                "conversation_id": record.get("conversation_id"),
            }
            decision = {
                "kind": "operation",
                "rationale": _bounded_text(requested_change, 500),
                "operation_id": operation["operation_id"],
                "operation_type": op_type,
            }
            return operation, lifecycle, decision

        with self._lock:
            return self._mutate(run_id, compute)

    def find_operation_by_key(
        self, run_id: str, idempotency_key: str,
    ) -> Optional[Dict[str, Any]]:
        """READ-ONLY lookup of an operation by its idempotency key —
        eligibility/idempotency decisions that must run BEFORE any
        external effect (owner order 2026-10-11, F1). Creates nothing,
        claims nothing."""
        if not idempotency_key:
            return None
        record = self.get_task(run_id) or {}
        for existing in record.get("operations") or []:
            if existing.get("idempotency_key") == idempotency_key:
                return copy.deepcopy(existing)
        return None

    def create_operation(
        self,
        run_id: str,
        *,
        op_type: str,
        requested_change: str,
        idempotency_key: Optional[str] = None,
        parent_operation_id: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        binding: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Persist one new operation on the task's current revision.

        ``extra`` carries caller-known provenance (e.g. an edit's
        invalidated evidence ids). It may only ADD keys — core identity
        and status fields are never overridden through it.

        Idempotency: when ``idempotency_key`` matches an existing
        operation on this task, the existing record is returned and NO
        duplicate is created — the same key replays the same operation
        (Stripe-style). The SAME key with a DIFFERENT payload (type or
        requested change) is a conflict and is rejected, never merged.
        Callers mint one key per intended external effect and reuse it
        only for retries of that same effect.

        The key is bound to a canonical payload hash and claimed in a
        TABLE with a uniqueness constraint, so two processes racing the
        same key produce one operation and one effect — the loser replays
        the winner's operation instead of creating a second one.
        """
        # Normalize with the CURRENT task revision so the binding digest
        # computed here is exactly the digest new_operation() persists.
        existing_record = self.get_task(run_id) or {}
        task_revision = (existing_record.get("task_revision") or {}).get(
            "revision")
        normalized_binding = normalize_operation_binding(
            binding,
            workspace_id=getattr(self.runs, "workspace_id", None),
            task_revision=task_revision,
        ) if binding is not None else None
        binding_sha256 = operation_binding_sha256(normalized_binding)
        payload_sha256 = _operation_payload_hash(
            op_type=op_type, requested_change=requested_change,
            parent_operation_id=parent_operation_id,
            binding_sha256=binding_sha256)
        # Mint the operation's identity ONCE, before the claim, so the
        # claim row and the task JSON can never disagree about which
        # operation this key names.
        operation_id = str(uuid.uuid4())
        if idempotency_key:
            # Cheap in-memory replay first. Claiming a key we are about to
            # replay would leave a claim row pointing at an operation id
            # that never lands, which later looks like a missing winner.
            existing_record = self.get_task(run_id) or {}
            for existing in existing_record.get("operations") or []:
                if existing.get("idempotency_key") != idempotency_key:
                    continue
                if (existing.get("operation_type") != op_type
                        or existing.get("requested_change")
                        != requested_change
                        or existing.get("binding_sha256") != binding_sha256):
                    raise TaskLifecycleError(
                        f"idempotency key {idempotency_key!r} already used "
                        f"for a different operation payload")
                return copy.deepcopy(existing)
            claim = self._claim_operation_key(
                run_id, idempotency_key, payload_sha256,
                operation_id, op_type)
            if claim is not None:
                if claim["payload_sha256"] != payload_sha256:
                    raise TaskLifecycleError(
                        f"idempotency key {idempotency_key!r} is already "
                        f"bound to a different operation payload")
                # Another process won this key: adopt its operation
                # rather than racing a second one into existence.
                for existing in (self.get_task(run_id) or {}).get(
                        "operations") or []:
                    if existing.get("operation_id") == claim[
                            "operation_id"]:
                        return copy.deepcopy(existing)
                return self._adopt_claimed_operation(
                    run_id, claim, op_type, requested_change,
                    parent_operation_id, binding=binding)

        def compute(record):
            ops = list(record["operations"])
            if idempotency_key:
                for existing in ops:
                    if existing.get("idempotency_key") == idempotency_key:
                        if (existing.get("operation_type") != op_type
                                or existing.get("requested_change")
                                != requested_change
                                or existing.get("binding_sha256")
                                != binding_sha256):
                            raise TaskLifecycleError(
                                f"idempotency key {idempotency_key!r} "
                                f"already used for a different operation "
                                f"payload")
                        return copy.deepcopy(existing), None, None
            operation = new_operation(
                task=record["task_revision"], op_type=op_type,
                requested_change=requested_change,
                idempotency_key=idempotency_key,
                parent_operation_id=parent_operation_id,
                binding=binding,
            )
            operation["operation_id"] = operation_id
            if extra:
                for key, value in extra.items():
                    if key not in operation:
                        operation[key] = copy.deepcopy(value)
            validate_operation(operation)
            updated_ops = ops + [operation]
            lifecycle = {
                "task_revision": record["task_revision"],
                "operations": updated_ops,
                "conversation_id": record.get("conversation_id"),
            }
            decision = {
                "kind": "operation",
                "rationale": _bounded_text(requested_change, 500),
                "operation_id": operation["operation_id"],
                "operation_type": op_type,
            }
            return operation, lifecycle, decision

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def attach_operation_field(
        self,
        run_id: str,
        operation_id: str,
        key: str,
        value: Any,
        *,
        expected_execution_id: Optional[str] = None,
        expected_value: Any = _ABSENT,
    ) -> Dict[str, Any]:
        """Add caller-known provenance to an existing operation record.

        Used when a fact is only known after execution (a canvas
        correction's invalidated evidence ids). Core identity and status
        fields can never be set through it — same rule as
        ``create_operation``'s ``extra``.

        ``expected_execution_id`` turns the attach into a conditional
        checkpoint write: the operation must still be the running claim
        held by THIS worker under the SAME execution id, the task
        authorization must still be non-terminal, and the task revision
        must still be the one the claim was taken under. The expected
        current value is checked in the same CAS computation, so a
        competing writer either wins the field before us (and our
        precondition fails on the retry) or sees our write. An absent
        expectation never authorizes replacement; a present value is a
        refusal, not an overwrite.
        """
        reserved = ("operation_id", "objective_id", "operation_type",
                    "status", "authorization", "idempotency_key",
                    "schema_version", "execution_id", "objective_revision",
                    "operation_binding", "binding_sha256")
        if key in reserved:
            raise TaskLifecycleError(
                f"'{key}' is a core operation field and cannot be attached")
        if expected_execution_id is None and expected_value is not _ABSENT:
            raise TaskLifecycleError(
                "expected_value requires expected_execution_id")
        conditional = expected_execution_id is not None

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                if conditional:
                    if op.get("status") != "running":
                        raise TaskLifecycleError(
                            f"operation {operation_id} is not running; a "
                            f"conditional checkpoint requires a running "
                            f"claim")
                    if op.get("claimed_by") != _current_worker_fingerprint():
                        raise TaskLifecycleError(
                            f"operation {operation_id} is claimed by another "
                            f"worker; conditional checkpoint refused")
                    if op.get("execution_id") != expected_execution_id:
                        raise TaskLifecycleError(
                            f"operation {operation_id} is bound to execution "
                            f"{op.get('execution_id')!r}, not "
                            f"{expected_execution_id!r}")
                    authorization = (record.get("task_revision") or {}).get(
                        "authorization")
                    if authorization in _TERMINAL_AUTHORIZATION:
                        raise TaskLifecycleError(
                            f"task authorization is {authorization!r}; "
                            f"conditional checkpoint refused")
                    current_revision = (record.get("task_revision")
                                        or {}).get("revision")
                    if (op.get("claimed_task_revision")
                            != current_revision):
                        raise TaskLifecycleError(
                            f"operation {operation_id} was claimed under task "
                            f"revision {op.get('claimed_task_revision')!r}, "
                            f"but the current revision is "
                            f"{current_revision!r}")
                    if expected_value is _ABSENT:
                        if key in op:
                            raise TaskLifecycleError(
                                f"field {key!r} is already present; absent "
                                f"precondition failed")
                    elif expected_value is None:
                        if key not in op or op.get(key) is not None:
                            raise TaskLifecycleError(
                                f"field {key!r} is not present and None; "
                                f"explicit-None precondition failed")
                    else:
                        if key not in op or op.get(key) != expected_value:
                            raise TaskLifecycleError(
                                f"field {key!r} does not equal the expected "
                                f"value")
                ops[index] = {**copy.deepcopy(op), key: copy.deepcopy(value)}
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "operation",
                    "rationale": f"attached {key}",
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                }
                return ops[index], lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    # ------------------------------------------------- assignment plan
    # The plan is orchestration state stored beside the task revision and
    # operations. Effect truth remains on the operation records; a step only
    # points at its operation. Every method below is domain-neutral.

    def get_assignment(self, run_id: str) -> Optional[Dict[str, Any]]:
        record = self.get_task(run_id)
        if not record:
            return None
        return record.get("assignment")

    def put_assignment(
        self,
        run_id: str,
        assignment: Dict[str, Any],
        *,
        rationale: str = "",
        terminal_task_version: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Persist a validated plan and, for verified completion, its episode."""
        from core.assignment_plan import validate_assignment

        validate_assignment(assignment)
        before_commit = None

        if (terminal_task_version is not None
                and assignment.get("status") == "completed"
                and assignment.get("completion_criteria")
                and (assignment.get("outcome") or {}).get("objective_met") is True):
            def stage_episode(session, run):
                from core.episode_service import stage_assignment_completion_episode

                stage_assignment_completion_episode(session, run, assignment)
            before_commit = stage_episode

        def compute(record):
            if (terminal_task_version is not None
                    and record["task_version"] != terminal_task_version):
                raise TaskLifecycleConcurrencyError("Assignment changed before completion")
            lifecycle = {
                "task_revision": record["task_revision"],
                "operations": record["operations"],
                "conversation_id": record.get("conversation_id"),
                "assignment": copy.deepcopy(assignment),
            }
            decision = {
                "kind": "assignment",
                "rationale": _bounded_text(rationale, 500),
                "assignment_id": assignment.get("assignment_id"),
                "state": assignment.get("status"),
                "plan_revision": assignment.get("plan_revision"),
            }
            return copy.deepcopy(assignment), lifecycle, decision

        with self._lock:
            return self._mutate(run_id, compute, before_commit=before_commit)

    def mutate_assignment(
        self,
        run_id: str,
        compute,
        *,
        rationale: str = "",
    ) -> Any:
        """Atomically read-modify-write the assignment plan.

        ``compute(record, assignment) -> (new_assignment, result)``. The
        callback sees the fresh record and plan under the same CAS write, so
        two workers cannot fork plan state silently.
        """
        from core.assignment_plan import validate_assignment

        def run(record):
            current = copy.deepcopy(record.get("assignment"))
            if current is None:
                raise TaskLifecycleError("task has no assignment plan")
            new_assignment, result = compute(record, current)
            validate_assignment(new_assignment)
            lifecycle = {
                "task_revision": record["task_revision"],
                "operations": record["operations"],
                "conversation_id": record.get("conversation_id"),
                "assignment": new_assignment,
            }
            decision = {
                "kind": "assignment",
                "rationale": _bounded_text(rationale, 500),
                "assignment_id": new_assignment.get("assignment_id"),
                "state": new_assignment.get("status"),
                "plan_revision": new_assignment.get("plan_revision"),
            }
            return result, lifecycle, decision

        with self._lock:
            return self._mutate(run_id, run)

    def mutate_assignment_and_task(
        self,
        run_id: str,
        compute,
        *,
        rationale: str = "",
        expected_wait_revision: Optional[int] = None,
        before_commit=None,
    ) -> Any:
        """Atomically read-modify-write the assignment AND task revision.

        ``compute(record, assignment) -> (new_assignment, result)`` keeps the
        existing ``mutate_assignment`` contract. A settlement that must also
        clear/reopen the question ledger returns the 3-tuple
        ``(new_assignment, result, transition)``; ``transition`` is one normal
        task transition applied to the FRESH record inside the SAME ``_mutate``
        CAS. Question resolution, step reopen, operation supersede and the
        accepted receipt therefore commit together or not at all.
        """
        from core.assignment_plan import validate_assignment

        def run(record):
            current = copy.deepcopy(record.get("assignment"))
            if current is None:
                raise TaskLifecycleError("task has no assignment plan")
            computed = compute(record, current)
            transition = None
            if isinstance(computed, tuple) and len(computed) == 3:
                new_assignment, result, transition = computed
            else:
                new_assignment, result = computed
            validate_assignment(new_assignment)
            new_revision = record["task_revision"]
            operations = list(record["operations"])
            if transition:
                new_revision, operations = apply_transition(
                    record["task_revision"], transition, operations)
                validate_task_revision(new_revision)
                operations = _supersede_gap_settlement_operations(
                    new_revision, operations, new_assignment, transition,
                    previous_task=record["task_revision"])
            lifecycle = {
                "task_revision": new_revision,
                "operations": operations,
                "conversation_id": record.get("conversation_id"),
                "assignment": new_assignment,
            }
            decision = {
                "kind": "assignment",
                "rationale": _bounded_text(rationale, 500),
                "assignment_id": new_assignment.get("assignment_id"),
                "state": new_assignment.get("status"),
                "plan_revision": new_assignment.get("plan_revision"),
            }
            return result, lifecycle, decision

        with self._lock:
            options = {}
            if before_commit is not None:
                options["before_commit"] = before_commit
            if expected_wait_revision is not None:
                options.update(retries=1, expected_wait_revision=expected_wait_revision)
            return self._mutate(run_id, run, **options)

    def _retire_superseded_waits(
        self, run_id: str,
    ) -> Optional[Dict[str, Any]]:
        """Atomically retire waits already satisfied by a verified receipt.

        The proof is recomputed from the fresh CAS record. Only the wait step
        and its recorded waiting operation move together; the requirement,
        question ledger and receipt are left untouched.
        """
        from core.assignment_plan import validate_assignment
        from core.employee_business_outcomes import retirable_wait_proofs

        def compute(record):
            current = record.get("assignment")
            if not isinstance(current, dict):
                return None, None, None
            operations = list(record.get("operations") or [])
            proofs = retirable_wait_proofs(current, operations)
            if not proofs:
                return None, None, None
            updated = copy.deepcopy(current)
            steps = {
                str(step.get("step_id") or ""): step
                for step in updated.get("steps") or []
                if isinstance(step, dict)
            }
            op_indexes = {
                str(operation.get("operation_id") or ""): index
                for index, operation in enumerate(operations)
                if isinstance(operation, dict)
            }
            audit = []
            for proof in proofs:
                step = steps.get(str(proof.get("step_id") or ""))
                operation_index = op_indexes.get(
                    str(proof.get("operation_id") or ""))
                if step is None or operation_index is None:
                    raise TaskLifecycleError(
                        "wait proof does not match a step and operation")
                operation = operations[operation_index]
                operations[operation_index] = transition_operation(
                    operation, "superseded")
                step["required"] = False
                step["status"] = "superseded"
                step["updated_at"] = _utc_now_iso()
                audit.append({
                    "step_id": proof["step_id"],
                    "operation_id": proof["operation_id"],
                    "requirement_id": proof["requirement_id"],
                    "receipt_step_id": proof["receipt_step_id"],
                    "receipt_operation_id": proof["receipt_operation_id"],
                    "correlation_id": proof["correlation_id"],
                    "blocked_operation": proof["blocked_operation"],
                    "blocks": list(proof["blocks"]),
                    "previous_step_status": "waiting",
                    "previous_operation_status": "waiting",
                    "required": False,
                    "status": "superseded",
                })
            validate_assignment(updated)
            lifecycle = {
                "task_revision": record["task_revision"],
                "operations": operations,
                "conversation_id": record.get("conversation_id"),
                "assignment": updated,
            }
            decision = {
                "kind": "assignment_wait_superseded",
                "rationale": _bounded_text(
                    "retired superseded wait(s) already satisfied by "
                    "verified business receipt(s)", 500),
                "assignment_id": updated.get("assignment_id"),
                "plan_revision": updated.get("plan_revision"),
                "retired_waits": audit,
            }
            if len(audit) == 1:
                decision.update({
                    "step_id": audit[0]["step_id"],
                    "operation_id": audit[0]["operation_id"],
                    "requirement_id": audit[0]["requirement_id"],
                    "receipt_step_id": audit[0]["receipt_step_id"],
                    "correlation_id": audit[0]["correlation_id"],
                })
            return copy.deepcopy(updated), lifecycle, decision

        with self._lock:
            return self._mutate(run_id, compute)

    # ------------------------------------------------- approval binding

    def request_operation_approval(
        self,
        run_id: str,
        operation_id: str,
        *,
        payload: Any,
        artifact_revision: Optional[str] = None,
        authorization_revision: Optional[str] = None,
        requested_by: str = "",
        purpose: str = "",
    ) -> Dict[str, Any]:
        """Record one concrete approval request bound to the exact payload.

        The operation moves to ``awaiting_approval``. Re-requesting the SAME
        payload is an idempotent replay. A different payload invalidates any
        existing approval and records a new request under the same operation
        (the effect has not run yet).
        """
        payload_sha256 = _approval_payload_hash(payload)
        request = {
            "payload_sha256": payload_sha256,
            "artifact_revision": _bounded_text(artifact_revision, 120) or None,
            "authorization_revision": (
                _bounded_text(authorization_revision, 120) or None),
            "requested_by": _bounded_text(requested_by, 200) or None,
            "purpose": _bounded_text(purpose, 300) or None,
            "requested_at": _utc_now_iso(),
        }

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                status = op.get("status")
                if status in ("applied", "failed", "cancelled", "superseded",
                              "conflict", "rejected", "uncertain"):
                    raise TaskLifecycleError(
                        f"operation {operation_id} is {status}; approval "
                        f"cannot be requested for a terminal operation")
                existing = op.get("approval_request") or {}
                existing_approval = op.get("approval") or {}
                same_request = (
                    existing.get("payload_sha256") == payload_sha256
                    and existing.get("artifact_revision")
                    == request["artifact_revision"]
                    and existing.get("authorization_revision")
                    == request["authorization_revision"]
                )
                if status == "approved" and same_request and existing_approval:
                    return copy.deepcopy(op), None, None
                if status == "awaiting_approval" and same_request:
                    return copy.deepcopy(op), None, None
                updated = copy.deepcopy(op)
                history = list(updated.get("approval_history") or [])
                if existing_approval:
                    history.append({
                        **copy.deepcopy(existing_approval),
                        "invalidated_at": _utc_now_iso(),
                        "invalidated_reason": "payload_or_revision_changed",
                    })
                updated["approval_history"] = history[-10:]
                updated["approval_request"] = request
                updated["approval"] = None
                updated.pop("approved_payload_sha256", None)
                updated.pop("approved_artifact_revision", None)
                updated.pop("approved_authorization_revision", None)
                if status in ("pending", "running", "approved"):
                    updated = transition_operation(
                        updated, "awaiting_approval")
                ops[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "approval_request",
                    "rationale": _bounded_text(purpose, 500),
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                    "payload_sha256": payload_sha256,
                }
                return copy.deepcopy(updated), lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    def approve_operation(
        self,
        run_id: str,
        operation_id: str,
        *,
        approved_by: str,
        payload_sha256: Optional[str] = None,
        artifact_revision: Optional[str] = None,
        authorization_revision: Optional[str] = None,
        note: str = "",
    ) -> Dict[str, Any]:
        """Approve the exact requested effect; the operation becomes runnable.

        The approval is refused when the payload digest or artifact revision
        differs from the request, and when the caller's authorization
        revision is stale. Repeating the same approval is an idempotent
        replay, not a second authorization.
        """
        if not str(approved_by or "").strip():
            raise TaskLifecycleError("an approval must name who approved it")

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                status = op.get("status")
                request = op.get("approval_request") or {}
                if not request:
                    raise TaskLifecycleError(
                        f"operation {operation_id} has no approval request")
                expected_payload = request.get("payload_sha256")
                if payload_sha256 and payload_sha256 != expected_payload:
                    raise TaskApprovalInvalidated(
                        "approval payload does not match the requested "
                        "effect")
                if (artifact_revision is not None
                        and str(artifact_revision or "")
                        != str(request.get("artifact_revision") or "")):
                    raise TaskApprovalInvalidated(
                        "the artifact changed after approval was requested")
                if (authorization_revision is not None
                        and str(authorization_revision or "")
                        != str(request.get("authorization_revision") or "")):
                    raise TaskApprovalInvalidated(
                        "authorization changed after approval was requested")
                if status == "approved":
                    existing = op.get("approval") or {}
                    if (existing.get("payload_sha256") == expected_payload
                            and str(existing.get("approved_by") or "")
                            == str(approved_by)):
                        return copy.deepcopy(op), None, None
                    raise TaskApprovalInvalidated(
                        "operation is already approved for a different "
                        "approval identity")
                if status != "awaiting_approval":
                    raise TaskLifecycleError(
                        f"operation {operation_id} is {status}, not "
                        f"awaiting_approval")
                approval = {
                    "payload_sha256": expected_payload,
                    "artifact_revision": request.get("artifact_revision"),
                    "authorization_revision": request.get(
                        "authorization_revision"),
                    "approved_by": _bounded_text(approved_by, 200),
                    "approved_at": _utc_now_iso(),
                    "note": _bounded_text(note, 500) or None,
                }
                updated = transition_operation(op, "approved")
                updated["approval"] = approval
                updated["approved_payload_sha256"] = expected_payload
                updated["approved_artifact_revision"] = request.get(
                    "artifact_revision")
                updated["approved_authorization_revision"] = request.get(
                    "authorization_revision")
                ops[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "approval",
                    "rationale": _bounded_text(
                        note or (request.get("purpose") or ""), 500),
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                    "approved_by": approved_by,
                    "payload_sha256": expected_payload,
                }
                return copy.deepcopy(updated), lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    def invalidate_approval(
        self,
        run_id: str,
        operation_id: str,
        *,
        reason: str,
    ) -> Dict[str, Any]:
        """Return an approved/prepared effect to awaiting_approval."""
        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                if op.get("status") not in (
                        "approved", "awaiting_approval", "running", "pending"):
                    raise TaskLifecycleError(
                        f"operation {operation_id} is {op.get('status')}; "
                        f"its approval cannot be invalidated")
                updated = copy.deepcopy(op)
                existing_approval = updated.get("approval") or {}
                history = list(updated.get("approval_history") or [])
                if existing_approval:
                    history.append({
                        **copy.deepcopy(existing_approval),
                        "invalidated_at": _utc_now_iso(),
                        "invalidated_reason": _bounded_text(reason, 300),
                    })
                updated["approval_history"] = history[-10:]
                updated["approval"] = None
                updated["approval_invalidated"] = {
                    "reason": _bounded_text(reason, 300),
                    "at": _utc_now_iso(),
                }
                if updated.get("status") != "awaiting_approval":
                    updated = transition_operation(
                        updated, "awaiting_approval")
                ops[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "approval_invalidated",
                    "rationale": _bounded_text(reason, 500),
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                }
                return copy.deepcopy(updated), lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    def record_uncertain_outcome(
        self,
        run_id: str,
        operation_id: str,
        *,
        reason: str,
        evidence: str = "",
        observed_by: str = "",
    ) -> Dict[str, Any]:
        """Mark an in-flight effect whose provider outcome is unknown.

        This is the adapter-facing arm of the same honest ``uncertain``
        state used for confirmed worker loss. It never guesses sent or
        not-sent and never returns the operation to ``pending``.
        """
        if not str(reason or "").strip():
            raise TaskLifecycleError(
                "an uncertain outcome requires a reason")

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                if op.get("status") == "uncertain":
                    return copy.deepcopy(op), None, None
                if op.get("status") != "running":
                    raise TaskLifecycleError(
                        f"operation {operation_id} is {op.get('status')}, "
                        f"not running; only an in-flight effect can become "
                        f"uncertain")
                updated = transition_operation(op, "uncertain")
                updated["outcome"] = "unknown"
                updated["needs_reconciliation"] = True
                updated["uncertainty_reason"] = _bounded_text(reason, 300)
                updated["uncertainty_evidence"] = _bounded_text(
                    evidence, 500)
                updated["uncertainty_observed_by"] = _bounded_text(
                    observed_by, 200)
                ops[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "operation_uncertain",
                    "rationale": _bounded_text(reason, 500),
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                }
                return copy.deepcopy(updated), lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    def set_operation_waiting(
        self,
        run_id: str,
        operation_id: str,
        *,
        waiting: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Move a running operation into its durable waiting state."""
        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                if op.get("status") == "waiting":
                    updated = copy.deepcopy(op)
                    updated["waiting"] = copy.deepcopy(waiting)
                    ops[index] = updated
                    return copy.deepcopy(updated), {
                        "task_revision": record["task_revision"],
                        "operations": ops,
                        "conversation_id": record.get("conversation_id"),
                    }, None
                if op.get("status") != "running":
                    raise TaskLifecycleError(
                        f"operation {operation_id} is {op.get('status')}, "
                        f"not running; it cannot start waiting")
                updated = transition_operation(op, "waiting")
                updated["waiting"] = copy.deepcopy(waiting)
                ops[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "operation",
                    "rationale": "waiting: " + _bounded_text(
                        (waiting or {}).get("state"), 200),
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                }
                return copy.deepcopy(updated), lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def record_delivery(
        self,
        run_id: str,
        *,
        execution_id: str,
        operation_ids: Optional[List[str]] = None,
        message_id: str,
        content_sha256: str,
        finalization_version: str = "",
        evidence_refs: Optional[List[str]] = None,
        status: str = "persisted_for_delivery",
    ) -> Dict[str, Any]:
        """Append one delivery record to the task's ledger.
        The final boundary: a delivery binds the exact message row and
        content hash that left the system, the operations and evidence it
        was built from, and the finalizer version that froze it. The
        ledger is append-only — re-delivering the same execution, row,
        and bytes is an idempotent replay, never a second record, so a
        retried turn cannot fork the history of what was sent. Re-finalizing
        the same row with DIFFERENT bytes is a distinct delivery: the
        ledger records what actually left, rather than pretending an
        earlier send covered it.
        """
        if not execution_id or not message_id or not content_sha256:
            raise TaskLifecycleError(
                "execution_id, message_id, and content_sha256 are required")

        def compute(record):
            existing = list(record.get("deliveries") or [])
            for delivery in existing:
                if (str(delivery.get("execution_id")) == str(execution_id)
                        and str(delivery.get("message_id")) == str(message_id)
                        and str(delivery.get("content_sha256"))
                        == str(content_sha256)):
                    # Same execution, same row, same bytes: replay.
                    return delivery, None, None
            delivery = new_delivery(
                execution_id=execution_id,
                operation_ids=list(operation_ids or []),
                message_id=message_id, content_sha256=content_sha256,
                finalization_version=finalization_version or "",
                evidence_refs=list(evidence_refs or []), status=status)
            lifecycle = {
                "task_revision": record["task_revision"],
                "operations": record["operations"],
                "deliveries": existing + [delivery],
                "conversation_id": record.get("conversation_id"),
            }
            decision = {
                "kind": "delivery",
                "rationale": f"delivered execution {execution_id} "
                             f"as message {message_id}",
                "delivery_id": delivery["delivery_id"],
                "execution_id": execution_id,
            }
            return delivery, lifecycle, decision

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def claim_execution(
        self,
        run_id: str,
        operation_id: str,
        execution_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Win the exclusive right to execute one operation.

        Reserving a record and performing its effect are DIFFERENT acts.
        Two processes can legitimately hold the same operation id — the
        idempotency key replayed — and if both then mutate, the record is
        singular while the effect is not. This claim is the arbiter: the
        operation moves pending→running exactly once, under the same
        version-CAS that orders every other mutation, so exactly one
        caller is told ``granted``.

        The claim records WHO holds it (an owner fingerprint) and WHEN.
        That is what later lets a recovery routine distinguish *confirmed*
        worker loss — this owner can no longer be the one running it — from
        a merely slow one, which is the difference between marking an
        operation uncertain and falsely accusing a live worker.

        Losers get ``granted: False`` plus the operation's actual state,
        and must wait for it or replay its result. A terminal operation
        reports ``already_complete`` rather than granting, so a retry
        after a finished effect never re-runs it.
        """
        owner = _current_worker_fingerprint()
        claimed_at = _utc_now_iso()

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                status = op.get("status")
                if status in ("pending", "approved"):
                    updated = transition_operation(
                        op, "running", execution_id=execution_id)
                    updated["claimed_by"] = owner
                    updated["claimed_at"] = claimed_at
                    # Bind the claim to the durable revisions it was taken
                    # under. Recovery uses identity, never a timeout alone,
                    # to decide whether the owner may still be alive.
                    updated["claimed_task_revision"] = (
                        record["task_revision"].get("revision"))
                    updated["claimed_operation_revision"] = op.get(
                        "objective_revision")
                    ops[index] = updated
                    lifecycle = {
                        "task_revision": record["task_revision"],
                        "operations": ops,
                        "conversation_id": record.get("conversation_id"),
                    }
                    decision = {
                        "kind": "operation",
                        "rationale": "execution claimed",
                        "operation_id": operation_id,
                        "operation_type": op.get("operation_type"),
                    }
                    return {
                        "granted": True,
                        "operation": copy.deepcopy(updated),
                    }, lifecycle, decision
                # Someone else holds it, or it is already done.
                return {
                    "granted": False,
                    "status": status,
                    "already_complete": status in (
                        "applied", "failed", "awaiting_approval",
                        "superseded", "cancelled", "conflict", "rejected",
                        "uncertain"),
                    "claimed_by": op.get("claimed_by"),
                    "operation": copy.deepcopy(op),
                }, None, None
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def mark_operation_uncertain(
        self,
        run_id: str,
        operation_id: str,
        *,
        lost_worker: str,
        confirmed: bool,
        evidence: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Expose an operation whose worker was lost as OUTCOME UNKNOWN.

        A confirmed-lost worker (``confirmed=True``) moves the operation
        to ``uncertain`` and it stays there until durable evidence
        reconciles it. A TIMEOUT is not confirmation: with ``confirmed``
        False this raises, because a slow worker may still be mid-mutation
        and calling its outcome unknown would either lie about a live
        effect or invite a duplicate.

        ``uncertain`` is deliberately one-way out of ``running`` and has no
        path back to ``pending``: re-running an edit whose write may have
        landed is the exact failure the execution claim prevents.
        """
        if not confirmed:
            raise TaskLifecycleError(
                "a timeout does not prove an outcome; worker loss must be "
                "CONFIRMED before an operation is marked uncertain")
        if not str(lost_worker or "").strip():
            raise TaskLifecycleError(
                "marking an operation uncertain must name the lost worker")

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                if op.get("status") == "uncertain":
                    return copy.deepcopy(op), None, None
                if op.get("status") != "running":
                    raise TaskLifecycleError(
                        f"operation {operation_id} is {op.get('status')}, "
                        f"not running; nothing to mark uncertain")
                updated = transition_operation(op, "uncertain")
                updated["outcome"] = "unknown"
                updated["needs_reconciliation"] = True
                updated["lost_worker"] = str(lost_worker)[:200]
                updated["uncertainty_evidence"] = _bounded_text(evidence, 500)
                ops[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "operation",
                    "rationale": f"worker {lost_worker} confirmed lost; "
                                 f"outcome unknown",
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                }
                return updated, lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    def recover_confirmed_worker_loss(
        self,
        run_id: str,
        *,
        is_worker_live,
    ) -> List[Dict[str, Any]]:
        """Expose operations stranded by CONFIRMED-lost workers.

        ``is_worker_live(fingerprint) -> bool`` is the caller's liveness
        probe: it must return False only when the worker is *known* gone
        (a different instance answering, a dead registration), never on a
        timeout. Anything inconclusive must answer True, which leaves the
        operation running and untouched.

        Only operations this process is not itself holding are considered,
        so a live worker can never mark its own in-flight work uncertain.
        """
        me = _current_worker_fingerprint()
        record = self.get_task(run_id)
        if record is None:
            return []
        stranded: List[Dict[str, Any]] = []
        for operation in list(record.get("operations") or []):
            if operation.get("status") != "running":
                continue
            owner = operation.get("claimed_by")
            if not owner:
                # A claim with no owner predates owner stamping; treat it
                # as un-attributable rather than guessing.
                continue
            if owner == me:
                continue
            try:
                live = bool(is_worker_live(owner))
            except Exception:
                live = True
            if live:
                continue
            updated = self.mark_operation_uncertain(
                run_id, operation["operation_id"], lost_worker=owner,
                confirmed=True,
                evidence=f"{owner} is no longer reachable; the operation "
                         f"was left running by that worker")
            stranded.append(updated)
        return stranded

    @_guarded
    def reconcile_uncertain_operation(
        self,
        run_id: str,
        operation_id: str,
        verdict: str,
        *,
        evidence: str,
        evidence_ref: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Settle an ``uncertain`` operation against durable evidence.

        The three verdicts mean three different things, and conflating
        them is how duplicates happen:

        * ``applied``      — evidence PROVES the effect landed. Record
          completion; a retry must not run it again.
        * ``not_applied``  — evidence PROVES it did not. The operation
          closes as failed and a retry is permitted, as a NEW operation
          linked by ``parent_operation_id``. The original record is
          never rewound, because the evidence describes a moment, not a
          rewindable state.
        * ``insufficient`` — the evidence proves neither. The operation
          STAYS uncertain and is reported as needing reconciliation. A
          timeout, an absent audit row, or "I could not tell" is not
          proof of absence: the write may have landed without leaving the
          trace being looked for.

        Every outcome requires evidence text, so an unexplained
        reconciliation cannot be recorded.
        """
        if verdict not in RECONCILIATION_VERDICTS:
            raise TaskLifecycleError(
                f"unknown reconciliation verdict '{verdict}'")
        if not str(evidence or "").strip():
            raise TaskLifecycleError(
                "reconciliation requires evidence; an unexplained outcome "
                "cannot be recorded")

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                if op.get("status") != "uncertain":
                    raise TaskLifecycleError(
                        f"operation {operation_id} is {op.get('status')}; "
                        f"only an uncertain operation is reconciled")
                record_entry = {
                    "verdict": verdict,
                    "evidence": _bounded_text(evidence, 500),
                    "evidence_ref": str(evidence_ref)[:200]
                    if evidence_ref else None,
                    "at": _utc_now_iso(),
                    "reconciled_by": _current_worker_fingerprint(),
                }
                if verdict == "insufficient":
                    updated = dict(copy.deepcopy(op))
                    updated["reconciliation"] = record_entry
                    updated["needs_reconciliation"] = True
                    ops[index] = updated
                else:
                    target = "applied" if verdict == "applied" else "failed"
                    updated = transition_operation(op, target)
                    updated["reconciliation"] = record_entry
                    updated["needs_reconciliation"] = False
                    updated.pop("uncertainty_evidence", None)
                ops[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "operation",
                    "rationale": f"reconciled {verdict}",
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                }
                return updated, lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def cancel_operation(
        self,
        run_id: str,
        operation_id: str,
    ) -> Dict[str, Any]:
        """Release a claimed-but-unperformed operation.

        Used when a lane reserved and claimed an operation and then
        declined to act: the effect did not happen, so the claim must not
        be left held (which would block every later attempt at the same
        key) and must not be recorded as applied.
        """
        return self.transition_operation(run_id, operation_id, "cancelled")

    @_guarded
    def acknowledge_receipt(
        self,
        run_id: str,
        delivery_id: str,
        *,
        acknowledgement: str,
        acknowledged_by: str,
    ) -> Dict[str, Any]:
        """Record an EXPLICIT client acknowledgement of one delivery.

        A server cannot prove a response was received: writing the bytes
        and returning HTTP 200 both prove only that the request was
        handled. Only an acknowledgement bound to this delivery — carrying
        its id, from a named acknowledger — may set
        ``receipt_acknowledged``, and the evidence is kept on the record
        so the claim is auditable rather than asserted.
        """
        if not str(acknowledgement or "").strip():
            raise TaskLifecycleError(
                "a receipt acknowledgement must carry evidence")
        if not str(acknowledged_by or "").strip():
            raise TaskLifecycleError(
                "a receipt acknowledgement must name who acknowledged")

        def compute(record):
            deliveries = list(record.get("deliveries") or [])
            for index, delivery in enumerate(deliveries):
                if delivery.get("delivery_id") != delivery_id:
                    continue
                if delivery.get("receipt_confirmed"):
                    return copy.deepcopy(delivery), None, None
                from datetime import datetime, timezone

                updated = dict(copy.deepcopy(delivery))
                updated["status"] = "receipt_acknowledged"
                updated["receipt_confirmed"] = True
                updated["receipt_acknowledgement"] = {
                    "evidence": _bounded_text(acknowledgement, 500),
                    "acknowledged_by": str(acknowledged_by)[:120],
                    "at": datetime.now(timezone.utc).isoformat(),
                }
                deliveries[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": record["operations"],
                    "deliveries": deliveries,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "delivery",
                    "rationale": f"receipt acknowledged for {delivery_id}",
                    "delivery_id": delivery_id,
                }
                return updated, lifecycle, decision
            raise TaskLifecycleError(f"delivery {delivery_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def transition_operation(
        self,
        run_id: str,
        operation_id: str,
        to_status: str,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Persist one operation status change through the guarded table."""
        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") == operation_id:
                    updated = transition_operation(op, to_status, **kwargs)
                    ops[index] = updated
                    lifecycle = {
                        "task_revision": record["task_revision"],
                        "operations": ops,
                        "conversation_id": record.get("conversation_id"),
                    }
                    decision = {
                        "kind": "operation",
                        "rationale": f"{op.get('status')} -> {to_status}",
                        "operation_id": operation_id,
                        "operation_type": op.get("operation_type"),
                    }
                    return updated, lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def verify_operation(
        self,
        run_id: str,
        operation_id: str,
        outcome: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Run the registered contract verifiers against an outcome and
        persist the verdict on the operation (Step 0 gap #4: verdicts
        bound to operation + evidence ids).

        The verdict NEVER changes the operation status — unknown stays
        unknown, and delivery claims remain the finalizer's job. Returns
        ``{"basis": ..., "met": True/False/None}``."""
        from core.task_outcome_contract import criteria_verdict

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") == operation_id:
                    basis, met = criteria_verdict(outcome or {})
                    updated = copy.deepcopy(op)
                    updated["verification"] = {
                        "basis": basis,
                        "met": met,
                        "contract_version": _contract_version(),
                    }
                    ops[index] = updated
                    lifecycle = {
                        "task_revision": record["task_revision"],
                        "operations": ops,
                        "conversation_id": record.get("conversation_id"),
                    }
                    decision = {
                        "kind": "verification",
                        "rationale": f"{basis}: {met}",
                        "operation_id": operation_id,
                        "operation_type": op.get("operation_type"),
                    }
                    return updated["verification"], lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)

    @_guarded
    def reconcile_outbound(
        self,
        run_id: str,
        operation_id: str,
        provider_state: str,
    ) -> Dict[str, Any]:
        """Reconcile an outbound operation against the provider's observed
        state (Step 3): ``sent`` → applied, ``not_sent`` → failed,
        ``unknown`` → stays in its current status with an explicit
        uncertainty marker. A timeout or lost response is therefore
        reported as outcome-uncertain — never claimed sent, never
        claimed failed without checking. Terminal operations are
        immutable: reconciling one is an error, not a silent overwrite.
        Returns the updated operation."""
        if provider_state not in ("sent", "not_sent", "unknown"):
            raise TaskLifecycleError(
                f"unknown provider state '{provider_state}'")

        def compute(record):
            ops = list(record["operations"])
            for index, op in enumerate(ops):
                if op.get("operation_id") != operation_id:
                    continue
                if op.get("status") in ("applied", "failed", "cancelled",
                                        "superseded", "conflict", "rejected"):
                    raise TaskLifecycleError(
                        f"cannot reconcile terminal operation "
                        f"{operation_id} ({op.get('status')})")
                import time as _time

                updated = copy.deepcopy(op)
                updated["reconciliation"] = {
                    "provider_state": provider_state,
                    "checked_at": _time.time(),
                }
                if provider_state == "unknown":
                    updated["outcome_uncertain"] = True
                    # Status untouched: uncertainty is a first-class outcome.
                else:
                    updated["outcome_uncertain"] = False
                    updated = transition_operation(
                        updated,
                        "applied" if provider_state == "sent" else "failed")
                ops[index] = updated
                lifecycle = {
                    "task_revision": record["task_revision"],
                    "operations": ops,
                    "conversation_id": record.get("conversation_id"),
                }
                decision = {
                    "kind": "reconciliation",
                    "rationale": f"{operation_id}: provider says "
                                 f"{provider_state}",
                    "operation_id": operation_id,
                    "operation_type": op.get("operation_type"),
                }
                return copy.deepcopy(updated), lifecycle, decision
            raise TaskLifecycleError(f"operation {operation_id} not found")

        with self._lock:
            return self._mutate(run_id, compute)


# ------------------------------------------------------- turn recording
# Thin adapters used by chat turn lanes (Step 1 wiring). They take the
# lane's already-computed facts — never recompute retrieval or rendering.

def _entities_from_items(items: List[str]) -> List[Dict[str, Any]]:
    return [{"id": str(item), "label": str(item), "aliases": [],
             "provenance_turn": None, "inferred": False}
            for item in (items or []) if str(item).strip()]


def _resolve_for_turn(lifecycle: "TaskLifecycle",
                      session: Dict[str, Any],
                      conversation_id: str) -> Optional[Dict[str, Any]]:
    """The conversation's active task preferring the turn-entry stashed
    run id, falling back to a fresh lookup. Cancelled tasks are
    terminal and resolve as absent (later work starts a new task)."""
    record = None
    stashed = (session or {}).get("_task_run_id") \
        if isinstance(session, dict) else None
    if stashed:
        try:
            record = lifecycle.get_task(stashed)
        except Exception:
            record = None
    if record is None and isinstance(session, dict):
        # EXPLICIT RESUME BINDING (owner order 2026-10-11 —
        # continuation binding): the turn's continuation leg resolved
        # a job and stashed its run id on the session. An explicitly
        # resumed job remains the execution target — ahead of the
        # conversation fallback, which would mint a drifting twin.
        # Validated (exists, not cancelled) or ignored.
        try:
            _seed = session.get("_continuation_seed") or {}
            _seed_run = str(_seed.get("run_id") or "")
            if _seed_run:
                _seeded = lifecycle.get_task(_seed_run)
                if _seeded is not None and (
                        (_seeded.get("task_revision") or {}).get(
                            "authorization") != "cancelled"):
                    record = _seeded
        except Exception:
            record = None
    if record is None:
        record = lifecycle.find_active_task(conversation_id)
    if (record is not None and
            (record.get("task_revision") or {}).get("authorization")
            == "cancelled"):
        return None
    return record


def _resolve_or_create(lifecycle: "TaskLifecycle",
                       session: Dict[str, Any],
                       conversation_id: str,
                       message: str,
                       entities: Optional[List[Dict[str, Any]]] = None,
                       requested_fields: Optional[List[str]] = None,
                       canvas_id: Optional[str] = None,
                       agent_id: Optional[str] = None,
                       ) -> Tuple[str, Optional[Dict[str, Any]], bool]:
    """Find the active task or create one, atomically: the file lock
    serializes the find→create window across processes (the version
    counter cannot guard creation — there is no row yet), while the
    caller-held ``_MUTATION_LOCK`` covers threads. Returns
    ``(run_id, record_or_None_if_created, was_created)`` and stashes
    the run id on the session in both cases. ``canvas_id`` (when the
    turn carries one) rides the new task's provenance so cross-session
    continuation can resume THIS job through the canvas identity."""
    with _creation_guard():
        record = _resolve_for_turn(lifecycle, session or {},
                                   conversation_id)
        # FIELD DERIVATION FROM THE ASK (2026-10-09 owner assignment):
        # when the caller passes no fields and the message is field-
        # shaped (pricing, lead time, etc.), derive them HERE — at the
        # point of creation OR at the point of resolution. Every begin
        # gets the same contract derivation, so no begin "forgets".
        if not requested_fields:
            try:
                from core.workbook_read_artifact import (
                    extract_field_requests,
                )
                requested_fields = [
                    str(f) for f in (
                        extract_field_requests([message]) or [])
                    if str(f).strip()][:6]
            except Exception:  # noqa: BLE001
                requested_fields = []
        if record is not None:
            run_id = record["run_id"]
            was_created = False
        else:
            provenance = {"requested_change": _bounded_text(message, 500)}
            if canvas_id:
                provenance["canvas_id"] = str(canvas_id)
            if agent_id:
                # AGENT IDENTITY ON THE JOB (round 57): durable workers
                # need the taught-lesson source; sessions do not persist
                # it and run rows may not carry it.
                provenance["agent_id"] = str(agent_id)
            created = lifecycle.create_task(
                conversation_id, message,
                entities=list(entities or []),
                requested_fields=list(requested_fields or []),
                provenance=provenance,
            )
            run_id = created["run_id"]
            record = None
            was_created = True
        if isinstance(session, dict):
            session["_task_run_id"] = run_id
        return run_id, record, was_created


class TaskAuthorizationError(TaskLifecycleError):
    """Raised when the current task revision does not authorize an action."""


class OperationExecutionClaimed(TaskLifecycleError):
    """Raised when another caller already holds the right to execute an
    operation. One operation RECORD is not one EFFECT: the caller that
    loses this claim must wait or replay, never mutate as well."""


READ_ONLY_ACTIONS = ("retrieve", "present", "calculate")
MUTATING_ACTIONS = ("edit", "outbound")
_TERMINAL_AUTHORIZATION = ("cancelled", "revoked")
# A delivery the SERVER wrote, versus a delivery the CLIENT acknowledged.
# The server cannot prove a response was received, so it never writes the
# second state on its own authority.
DELIVERY_STATUSES = ("persisted_for_delivery", "receipt_acknowledged",
                     "superseded")


# Scope validators are REGISTERED CALLABLES, not labels. A caller naming a
# validator proves nothing; the lifecycle resolves the name and RUNS it.
# An unregistered name is refused, so permission can never be established
# by asserting who vouched for it.
_SCOPE_VALIDATORS: Dict[str, Any] = {}


def register_scope_validator(name: str):
    """Register the callable that may approve widening a task's scope."""
    def decorate(fn):
        _SCOPE_VALIDATORS[str(name)] = fn
        return fn
    return decorate


def _run_scope_validator(name: str, action: str, message: str,
                         context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Resolve and run a registered scope validator."""
    validator = _SCOPE_VALIDATORS.get(str(name or ""))
    if validator is None:
        raise TaskAuthorizationError(
            f"scope validator {name!r} is not registered; permission "
            f"cannot be established by naming a validator")
    try:
        approved = validator(action, message, context or {})
    except Exception as exc:
        raise TaskAuthorizationError(
            f"scope validator {name!r} failed to decide: {exc}")
    if not approved:
        raise TaskAuthorizationError(
            f"scope validator {name!r} refused {action} for this request")
    return {"validator": str(name), "approved": True}


def expand_task_scope(
    lifecycle: "TaskLifecycle",
    run_id: str,
    action: str,
    *,
    granted_by_message: str,
    validator: str,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Widen a task's scope for one action, and persist WHY.

    A new user request may legitimately expand a previously granted scope:
    "fix the draft" on a task scoped to retrieval is a real widening. The
    widening requires the user's own text for this turn AND a registered
    validator that actually RUNS and approves that action for that text —
    naming a validator is not enough, and there is no free-form
    permission label. The grant is written as a task revision BEFORE
    execution, recording the words, the validator that approved them, and
    the revision it landed on.
    """
    if action not in MUTATING_ACTIONS:
        raise TaskLifecycleError(
            f"only mutating actions can be granted, not '{action}'")
    if not str(granted_by_message or "").strip():
        raise TaskAuthorizationError(
            "a scope grant must carry the user's own request text")
    record = lifecycle.get_task(run_id)
    if record is None:
        raise TaskAuthorizationError(f"task {run_id} is not resolvable")
    revision = record.get("task_revision") or {}
    if revision.get("authorization") in _TERMINAL_AUTHORIZATION:
        raise TaskAuthorizationError(
            f"task is {revision.get('authorization')}; scope cannot expand")
    scope = [str(a) for a in (revision.get("authorized_actions") or [])]
    if action in scope:
        return {"run_id": run_id, "action": action, "scope": scope,
                "expanded": False}
    # The validator must approve THIS action for THIS text.
    approval = _run_scope_validator(
        validator, action, granted_by_message, context)
    scope.append(action)
    provenance = copy.deepcopy(revision.get("provenance") or {})
    grants = list(provenance.get("scope_grants") or [])
    grants.append({
        "action": action,
        "granted_by_message": _bounded_text(granted_by_message, 500),
        "validator": approval["validator"],
        "validated": True,
        "at_revision": int(revision.get("revision") or 0) + 1,
    })
    provenance["scope_grants"] = grants
    lifecycle.apply_transition(run_id, {
        "kind": "authorize_execute",
        "requested_change": f"scope granted: {action}",
        "approval": "authorized",
        "authorized_actions": scope,
        "provenance": provenance,
    })
    return {"run_id": run_id, "action": action, "scope": scope,
            "expanded": True, "validator": approval["validator"]}


def check_turn_authorization(
    lifecycle: "TaskLifecycle",
    run_id: Optional[str],
    action: str,
    expected_revision: Optional[int] = None,
) -> Dict[str, Any]:
    """Validate that the CURRENT task revision authorizes ``action``.

    The pre-execution gate: a turn consults the lifecycle before any tool
    runs, so an unauthorized or drifted turn never reaches the world.
    Returns a decision dict; raises ``TaskAuthorizationError`` when the
    action is not permitted. Permission is the PERSISTED task scope and
    nothing else — there is no per-call bypass. Rules, in order:

    * no task, cancelled, or revoked → denied (terminal);
    * ``expected_revision`` that no longer matches the persisted
      revision → denied as stale, so a turn that decided against an
      older revision cannot execute against a newer one;
    * a mutating action must be named by the task's scope; widen it
      first with ``expand_task_scope`` if the user's own request
      justifies it;
    * an operation awaiting approval may not execute;
    * read-only actions are allowed on any non-terminal task.
    """
    if action not in READ_ONLY_ACTIONS + MUTATING_ACTIONS:
        raise TaskLifecycleError(f"unknown action '{action}'")
    if not run_id:
        raise TaskAuthorizationError("no active task for this action")
    record = lifecycle.get_task(run_id)
    if record is None:
        raise TaskAuthorizationError(
            f"task {run_id} is not resolvable for {action}")
    revision = record.get("task_revision") or {}
    current = int(revision.get("revision") or 0)
    authorization = revision.get("authorization")
    if authorization in _TERMINAL_AUTHORIZATION:
        raise TaskAuthorizationError(
            f"task is {authorization}; {action} is not permitted")
    if expected_revision is not None and \
            int(expected_revision) != current:
        raise TaskAuthorizationError(
            f"revision drift: decision made against revision "
            f"{expected_revision}, current is {current}")
    granted = [str(a) for a in (revision.get("authorized_actions") or [])]
    if action in MUTATING_ACTIONS:
        if action not in granted:
            raise TaskAuthorizationError(
                f"task scope is {granted or 'empty'}; it does not name "
                f"{action}")
        if authorization == "pending_approval":
            raise TaskAuthorizationError(
                f"task authorization is pending_approval; {action} "
                "is not permitted")
    return {
        "run_id": run_id,
        "action": action,
        "allowed": True,
        "revision": current,
        "authorization": authorization or "read_only",
        "basis": "task_scope" if action in MUTATING_ACTIONS else "read_only",
        "scope": granted,
    }


def begin_retrieval_turn(
    lifecycle: "TaskLifecycle",
    session: Dict[str, Any],
    conversation_id: str,
    message: str,
    execution_id: Optional[str],
    items: Optional[List[str]] = None,
    requested_fields: Optional[List[str]] = None,
    canvas_id: Optional[str] = None,
    agent_id: Optional[str] = None,
) -> tuple:
    """Persist the retrieval INTENTION before execution (Step 2).

    Resolves the conversation's task (creating it on first contact,
    binding ``canvas_id`` into a new task's provenance when the turn
    carries one), applies ``research_and_present`` when continuing one,
    and opens a ``retrieve`` operation in ``pending`` — nothing has run
    yet. The caller executes, then settles with ``finish_retrieval_turn``.
    A failure between the two leaves a durable pending operation with
    zero tool effects. Returns ``(run_id, operation_id)``.
    """
    run_id, record, was_created = _resolve_or_create(
        lifecycle, session, conversation_id, message,
        entities=_entities_from_items(items),
        requested_fields=list(requested_fields or []),
        canvas_id=canvas_id,
        agent_id=agent_id)
    if not was_created:
        # FIELD-CONTRACT BACKFILL (2026-10-09, owner assignment): an
        # existing task whose revision carries NO requested fields
        # adopts this turn's fields — the ask IS the authority for what
        # the job needs, and a pricing-shaped ask on a fields-less job
        # left successor row reads with an empty contract (live
        # A9/A10: read_returned_no_receipt while the isolated drive
        # bound six candidates). Fields are only ever ADDED here, never
        # replaced — existing contracts stand.
        # ENTITIES ARE NEVER REPLACED (owner order 2026-10-11 —
        # continuation binding): a resumed job's durable subject set is
        # the job's scope; a later turn's mined tokens (locator words
        # like "Tennsmith row 338" mining "338") are NOT new subjects
        # and must not overwrite it. Only a task with no entities of
        # its own adopts this turn's items.
        _rev = ((record or {}).get("task_revision") or {})
        # ``goal_text`` is the canonical persisted objective for revision 1
        # (and for already-persisted rows); ``objective_text`` is written by
        # a revise. Treat either as the existing objective so a normal task
        # is never mistaken for an empty shell.
        _objective = str(
            _rev.get("objective_text") or _rev.get("goal_text")
            or "").strip()
        _needs_fields = bool(requested_fields) and not (
            _rev.get("requested_fields") or [])
        # BACKFILL: the field contract is additive, and a denied-edit-lane
        # shell (empty objective, no entities) gains this turn's authorized
        # ask and items. Both cases are one revise with the existing fields,
        # entities and output preferences where present — exactly once.
        if _needs_fields or not _objective:
            transition = {
                "kind": "revise_objective",
                "requested_change": _bounded_text(message, 500),
                "entities": (list(_rev.get("entities") or [])
                             or _entities_from_items(items)),
                "requested_fields": (list(_rev.get("requested_fields") or [])
                                     or list(requested_fields or [])),
            }
            if not _objective:
                # A genuine shell recovers its material objective; a named
                # task keeps its canonical goal_text and does not mint the
                # 500-character compatibility key.
                transition["objective_text"] = _bounded_text(message, 500)
            _rev = lifecycle.apply_transition(run_id, transition)
        lifecycle.apply_transition(run_id, {
            "kind": "research_and_present",
            "requested_change": _bounded_text(message, 500),
            "output_preferences": _rev.get("output_preferences") or {},
        })
    # Pre-execution gate: after the revision this turn will act on is
    # settled, before the operation exists. A denial leaves the task
    # untouched — no operation, no tool effect.
    check_turn_authorization(lifecycle, run_id, "retrieve")
    operation = lifecycle.create_operation(
        run_id, op_type="retrieve",
        requested_change=_bounded_text(message, 500))
    return run_id, operation["operation_id"]


def finish_retrieval_turn(
    lifecycle: "TaskLifecycle",
    run_id: Optional[str],
    operation_id: Optional[str],
    structured_result: Optional[Dict[str, Any]],
    execution_id: Optional[str],
    complete: bool,
    execution: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Settle a begun retrieval after execution (Step 2).

    Moves the operation pending→running→applied (complete, binding the
    observed evidence) or pending→running (incomplete — started but
    partial). Reconciles entities against the observed items
    (additions/removals via ``revise_objective``) and fills requested
    fields when the task has none yet. Returns the run id, or None
    when there was nothing to settle.
    """
    if not run_id or not operation_id:
        return None
    structured_result = structured_result or {}
    observed = [str(item) for item in
                (structured_result.get("requested_items") or [])
                if str(item).strip()]
    record = lifecycle.get_task(run_id)
    if record is None:
        return None
    current_ids = [str(e.get("id")) for e in
                   (record["task_revision"].get("entities") or [])]
    needs_fields = bool(structured_result.get("requested_fields")) and not (
        record["task_revision"].get("requested_fields"))
    # SCOPE PROTECTION (round 40 reviewer correction 1): observation binds
    # NEW DISTINCT items only and never shrinks or aliases the tasked set.
    # Eight requested items became eleven because descriptive aliases of
    # the same machines ("Roper Whitney", "Linmac Bead Roller", ...) were
    # added as entities; a partial observation could equally DROP tasked
    # items. An observed token whose normalized form overlaps a
    # PRE-EXISTING tasked entity (substring either way) is coverage of
    # the same item — never a scope expansion; tasked items are never
    # removed by observation. Comparisons stay against the tasked set
    # only: distinct new observations in one batch (M-3, M-30) are each
    # additions, not aliases of one another.
    def _norm(s: Any) -> str:
        return re.sub(r"[^a-z0-9]", "", str(s).lower())
    _cur_norm = [_norm(i) for i in current_ids if _norm(i)]
    _added = []
    for o in observed:
        _o_norm = _norm(o)
        if not _o_norm or any(
                _o_norm in c or c in _o_norm for c in _cur_norm):
            continue
        _added.append(o)
    # Only ACTUAL distinct additions revise the objective. A partial
    # observation of the tasked set (M-1 seen, M-2 not) is coverage of
    # the same scope — not a scope change, and never a rewrite of the
    # tasked entity objects.
    needs_entities = bool(_added)
    needs_fields = needs_fields and not needs_entities
    if needs_entities or needs_fields:
        # One revision binds what observation taught us (new distinct
        # entities and/or fields); the tasked set is preserved — existing
        # entity objects keep their metadata, additions are appended.
        removed = []
        lifecycle.apply_transition(run_id, {
            "kind": "revise_objective",
            "requested_change": "observed items differ from tasked items",
            "entities": (
                list(record["task_revision"].get("entities") or [])
                + _entities_from_items(_added)
            ) if needs_entities else list(
                record["task_revision"].get("entities") or []),
            "removed_entity_ids": removed,
            "requested_fields": list(
                structured_result.get("requested_fields") or [])
            if needs_fields else list(
                record["task_revision"].get("requested_fields") or []),
        })
        record = lifecycle.get_task(run_id) or record
    # IDEMPOTENT SETTLE (2026-10-04 observation run): the multi-source
    # turn now has more than one settle site (the deterministic lanes,
    # the ledger arms, the requirement chain) and a second settle hit
    # 'illegal operation transition running -> running', discarding
    # that settle's execution facts and questions. Settling an already
    # settled operation is a REPLAY, not an error — skip transitions
    # the operation has already made.
    current_status = next(
        (op.get("status") for op in
         (lifecycle.get_task(run_id) or {}).get("operations") or []
         if op.get("operation_id") == operation_id), None)
    if current_status == "pending":
        lifecycle.transition_operation(
            run_id, operation_id, "running", execution_id=execution_id)
    # EXECUTION FACTS attach for EVERY settle outcome (round 36 reviewer
    # correction 2): the attach previously lived below the `if not
    # complete: return` early return, so every failed / chained /
    # incomplete settle persisted an operation row with NO execution
    # facts — the ledger's core requirement (proposals, invocations and
    # outcomes linked by operation identity) silently unmet exactly
    # where the outcomes were worst. Provenance is completeness-neutral:
    # attach now, before the completeness branches. A genuine attach
    # failure is LOGGED, never swallowed silently.
    if execution is not None:
        try:
            lifecycle.attach_operation_field(
                run_id, operation_id, "execution",
                normalize_execution_facts(execution))
        except Exception as _attach_err:  # noqa: BLE001 — provenance, not status
            logger.warning(
                "[job-work-ledger] execution-facts attach failed for op %s: "
                "%r", operation_id, _attach_err)
    if not complete:
        return run_id
    if current_status != "applied":
        lifecycle.transition_operation(
            run_id, operation_id, "applied",
            evidence_revision=structured_result.get("evidence_revision"),
            execution_id=execution_id)
    attempt = structured_result.get("attempt_id")
    lifecycle.apply_transition(run_id, {
        "kind": "attach_evidence",
        "requested_change": "observed retrieval evidence",
        "evidence": {
            "evidence_id": attempt or str(uuid.uuid4()),
            "entity_ids": observed,
            "evidence_revision": structured_result.get("evidence_revision"),
        },
    })
    return run_id
    return run_id


def find_uncertain_operations(lifecycle: "TaskLifecycle",
                             conversation_id: Optional[str] = None
                             ) -> List[Dict[str, Any]]:
    """Operations whose outcome is unknown and which need reconciliation.

    This is what a conversation reads to tell the user the truth: an
    effect whose outcome is genuinely unknown, rather than a reply that
    implies everything either happened or did not.
    """
    found: List[Dict[str, Any]] = []
    runs = lifecycle.runs.list_runs(include_terminal=True, limit=500)
    for run in runs:
        record = lifecycle.get_task(run["id"])
        if record is None:
            continue
        if conversation_id and \
                record.get("conversation_id") != conversation_id:
            continue
        for operation in record.get("operations") or []:
            if operation.get("status") == "uncertain" or \
                    operation.get("needs_reconciliation"):
                found.append({
                    "run_id": record["run_id"],
                    "conversation_id": record.get("conversation_id"),
                    "operation": operation,
                })
    return found


def uncertainty_notice(operation: Dict[str, Any]) -> Dict[str, Any]:
    """The user-facing description of an operation of unknown outcome.

    Deliberately says the outcome is unknown and that a check is needed.
    It never claims the change did not happen (which would invite a
    duplicate) and never claims it did (which would be a lie).
    """
    op_type = operation.get("operation_type") or "change"
    lost = operation.get("lost_worker")
    return {
        "outcome": "unknown",
        "needs_reconciliation": True,
        "operation_id": operation.get("operation_id"),
        "operation_type": op_type,
        "message": (
            f"I started a {op_type} but lost contact before I could "
            f"confirm whether it was applied. I have not repeated it. "
            f"Check the current state, then tell me whether to try again."
        ),
        "lost_worker": lost,
        "retry_is_safe": False,
    }


# ---------------------------------------------------------------------------
# Job-work ledger — open questions, selection, and the settle-time recorder
# ---------------------------------------------------------------------------

def open_unresolved_questions(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The OPEN questions on a task record — the only set continuation
    and completion checks may read. A resolved question is history: it
    keeps its text on the revision for audit but never resurfaces."""
    if not isinstance(record, dict):
        return []
    revision = record.get("task_revision") or {}
    return [q for q in (revision.get("unresolved") or [])
            if isinstance(q, dict) and q.get("status") == "open"]


def _slim_question(question: Dict[str, Any]) -> Dict[str, Any]:
    """The selection-facing projection of one open question."""
    return {
        "question_id": question.get("question_id"),
        "item": question.get("item") or "",
        "question": question.get("question") or "",
        "kind": question.get("kind"),
        "next_action": question.get("next_action"),
        "decision_owner": question.get("decision_owner"),
        "inputs": question.get("inputs"),
        "attempts": int(question.get("attempts") or 0),
    }


def next_unfinished_work(
    record: Dict[str, Any],
    *,
    attempt_cap: int = UNRESOLVED_ATTEMPT_CAP,
    max_actions: int = 3,
    by: str = "planner",
) -> Dict[str, Any]:
    """Select the next useful work from the OPEN question set.

    Three classes, never conflated (2026-10-04 reviewer corrections):
    EXECUTABLE questions (verification, missing_evidence) carry an
    agent-runnable next action and stay selectable under the attempt
    budget; OWNER decisions are surfaced for the owner to settle —
    never auto-executed; EXHAUSTED questions spent their budget and are
    reported, not retried. Item match status, freshness, and owner
    approval are separate dimensions of completion — none of them
    substitutes for another here."""
    actions: List[Dict[str, Any]] = []
    owner_decisions: List[Dict[str, Any]] = []
    exhausted: List[Dict[str, Any]] = []
    for question in open_unresolved_questions(record):
        slim = _slim_question(question)
        if question.get("kind") == "business_decision":
            owner_decisions.append(slim)
        elif int(question.get("attempts") or 0) >= attempt_cap:
            exhausted.append(slim)
        elif question.get("next_action"):
            actions.append(slim)
    return {
        "actions": actions[:max_actions],
        "owner_decisions": owner_decisions,
        "exhausted": exhausted,
    }


#: Lease default for claims written before expiry was persisted, and
#: the fallback for callers that pass none. A caller's NEW ttl never
#: reinterprets another worker's existing lease (owner order
#: 2026-10-11, F3).
DEFAULT_CLAIM_TTL_S = 120.0


def _claim_is_fresh(claim: Dict[str, Any], now: float) -> bool:
    """A claim is fresh until ITS OWN recorded expiry — the ttl
    persisted when the lease was acquired. Claims written before
    expiry was persisted carry no ttl and fall back to
    DEFAULT_CLAIM_TTL_S; they are never re-interpreted by a caller's
    ttl."""
    if not isinstance(claim, dict) or not claim:
        return False
    try:
        at = float(claim.get("at"))
    except (TypeError, ValueError):
        return False
    try:
        ttl = float(claim.get("ttl"))
    except (TypeError, ValueError):
        ttl = DEFAULT_CLAIM_TTL_S
    return (now - at) < ttl


def claim_questions_for_execution(
        lifecycle: "TaskLifecycle",
        run_id: str,
        question_ids: List[str],
        *,
        by: str,
        ttl_seconds: float = DEFAULT_CLAIM_TTL_S,
) -> List[str]:
    """DURABLE EXECUTION CLAIMS (round 53): attempt counters are retry
    bounds, not locks. A claim is written onto the question itself
    (durable, restart-surviving) with its OWN expiry; a fresh claim by
    another worker refuses. Renewal (same holder) refreshes at+ttl.
    Returns the ids actually claimed."""
    import time as _time

    record = lifecycle.get_task(run_id)
    if record is None:
        return []
    now = _time.time()
    claimable: List[Dict[str, Any]] = []
    for q in open_unresolved_questions(record):
        qid = str(q.get("question_id") or "")
        if qid not in set(map(str, question_ids or [])):
            continue
        prev = q.get("exec_claim") or {}
        if prev and _claim_is_fresh(prev, now) \
                and str(prev.get("by")) != by:
            continue
        claimable.append({
            "question_id": qid, "by": by,
            "at": now, "ttl": float(ttl_seconds),
        })
    if not claimable:
        return []
    lifecycle.apply_transition(run_id, {
        "kind": "record_unresolved",
        "requested_change": (
            f"{len(claimable)} execution claim(s) by {by}"),
        "claims": claimable,
        "source_operation": None,
    })
    return [c["question_id"] for c in claimable]


def resolve_unresolved_questions_fenced(
        lifecycle: "TaskLifecycle",
        run_id: str,
        *,
        question_ids: List[str],
        by: str,
        ttl_seconds: float,
        resolution: Optional[Dict[str, Any]] = None,
        keep_open_detail: Optional[str] = None,
) -> List[str]:
    """FENCED settlement (round 56): ownership validation runs INSIDE
    the CAS mutation — a takeover between an external check and this
    write fails the write (compute re-runs on version conflict and
    re-validates the claim). Resolves the questions when ``resolution``
    is given; with ``keep_open_detail`` the questions stay open with the
    detail recorded on a bounded bump of evidence (no resolution)."""
    import time as _time

    def compute(record):
        now = _time.time()
        ids = {str(q) for q in (question_ids or [])}
        unresolved = list(
            (record.get("task_revision") or {}).get("unresolved") or [])
        target_indexes = []
        for i, q in enumerate(unresolved):
            if str(q.get("question_id")) in ids \
                    and q.get("status") == "open":
                claim = q.get("exec_claim") or {}
                # LEASE SEMANTICS (owner order 2026-10-11, F3): the
                # fence validates THIS claim's own expiry — a caller's
                # ttl never extends another worker's lease. Claims
                # without a persisted ttl fall back to the caller's
                # value (legacy records only).
                if claim.get("ttl") is not None:
                    fresh = _claim_is_fresh(claim, now)
                else:
                    try:
                        fresh = (now - float(
                            claim.get("at"))) < ttl_seconds
                    except (TypeError, ValueError):
                        fresh = False
                if not (claim and str(claim.get("by")) == by and fresh):
                    raise TaskLifecycleConcurrencyError(
                        "settlement fence: question ownership changed "
                        f"before the write ({q.get('question_id')})")
                target_indexes.append(i)
        if not target_indexes:
            return [], None, None
        for i in target_indexes:
            q = unresolved[i]
            if resolution:
                unresolved[i] = {
                    **q, "status": "resolved",
                    "resolved_at": _utc_now_iso(),
                    "resolution": _bounded_text(resolution, 400),
                }
            elif keep_open_detail:
                unresolved[i] = {
                    **q,
                    "evidence": _bounded_text(
                        f"{q.get('evidence') or ''}; {keep_open_detail}",
                        500),
                }
        new_task = dict(record["task_revision"])
        new_task["unresolved"] = unresolved
        lifecycle_payload = {
            "task_revision": new_task,
            "operations": list(record.get("operations") or []),
            "conversation_id": record.get("conversation_id"),
        }
        return ([unresolved[i]["question_id"]
                 for i in target_indexes], lifecycle_payload, {
            "kind": "record_unresolved",
            "rationale": ("fenced resolution" if resolution
                          else "fenced keep-open detail"),
            "question_ids": question_ids,
        })

    return lifecycle._mutate(run_id, compute)


def verify_question_claims(
        lifecycle: "TaskLifecycle",
        run_id: str,
        question_ids: List[str],
        *,
        by: str,
        ttl_seconds: float = 120.0,
) -> List[str]:
    """SETTLE OWNERSHIP (round 54): the ids this worker STILL owns — a
    stale holder whose lease expired (another worker re-claimed) must
    not settle. Attempt-counter bounds and CAS writes make the CLAIM
    atomic; this check closes the settle side."""
    import time as _time

    record = lifecycle.get_task(run_id)
    if record is None:
        return []
    now = _time.time()
    owned = []
    for q in open_unresolved_questions(record):
        qid = str(q.get("question_id") or "")
        if qid not in set(map(str, question_ids or [])):
            continue
        claim = q.get("exec_claim") or {}
        # LEASE SEMANTICS (owner order 2026-10-11, F3): ownership is
        # judged by the claim's own persisted expiry.
        if claim and str(claim.get("by")) == by and _claim_is_fresh(
                claim, now):
            owned.append(qid)
    return owned


def migrate_attempt_budgets(
        lifecycle: "TaskLifecycle",
        run_id: str,
        record: Optional[Dict[str, Any]] = None) -> int:
    """One-time RECORDED migration (round 43): attempt budgets exhausted
    before the receipt-to-action fix (round 42) are reset once per job,
    via a decision-logged transition. Runs on EVERY settle regardless of
    whether new questions are derived — the historical repair must not
    depend on fresh evidence arriving first. After it runs, the standing
    material-change rule governs (a re-derived read targeting a different
    source/action resets; identical rediscovery does not). Returns the
    number of budgets reset."""
    record = record or lifecycle.get_task(run_id)
    if record is None:
        return 0
    _open_qs = open_unresolved_questions(record)
    _exhausted = {str(q.get("question_id")): q for q in _open_qs
                  if int(q.get("attempts") or 0) >= UNRESOLVED_ATTEMPT_CAP}
    if not _exhausted:
        return 0
    # ONE-TIME, DURABLE: the marker lives in the task revision (written
    # by the migration transition itself), so repeated settles and
    # restarts never reset the same budget twice. get_task surfaces the
    # revision; it does NOT surface decision_log — the original check
    # read an always-empty list and never marked done.
    _migration_done = bool(
        (record.get("task_revision") or {}).get("attempt_budget_migrated"))
    if _migration_done:
        return 0
    try:
        lifecycle.apply_transition(run_id, {
            "kind": "record_unresolved",
            "requested_change": (
                "attempt-budget migration: exhaustion accrued before "
                "the receipt-to-action fix (round 42); budgets reset "
                "once, recorded here"),
            "attempts": [
                {"question_id": _qid, "set": 0}
                for _qid in _exhausted],
            "source_operation": None,
            "budget_migration": True,
        })
        return len(_exhausted)
    except Exception:
        return 0


def add_unresolved_questions(
    lifecycle: "TaskLifecycle",
    run_id: str,
    questions: List[Dict[str, Any]],
    *,
    source_operation: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Append NEW open questions to the task (durable, idempotent).

    A question already open with the same (item, text) is not re-added —
    a later read re-deriving the same gap is the same question, tracked
    by the attempts counter, not a growing list."""
    record = lifecycle.get_task(run_id)
    if record is None:
        return []
    already_open = {_question_key(q)
                    for q in open_unresolved_questions(record)}
    # RESOLVED NON-RECURRENCE (round 54): a question whose identical
    # (item, text) twin was already RESOLVED is identical rediscovery —
    # it must not reopen (the completed action stays completed). A
    # materially different successor has different text by construction.
    _resolved_twins = {}
    for q in (record.get("task_revision") or {}).get("unresolved") or []:
        if q.get("status") == "resolved":
            _resolved_twins[_question_key(q)] = q
    fresh: List[Dict[str, Any]] = []
    for question in questions:
        entry = _normalize_question(question, operation=source_operation)
        if _question_key(entry) in already_open:
            continue
        _twin = _resolved_twins.get(_question_key(entry))
        if _twin is not None and (
                (dict(_twin.get("inputs") or {})) ==
                (dict(entry.get("inputs") or {}))):
            continue  # identical rediscovery of a resolved question
        already_open.add(_question_key(entry))
        fresh.append(entry)
    if not fresh:
        return []
    lifecycle.apply_transition(run_id, {
        "kind": "record_unresolved",
        "requested_change": f"{len(fresh)} open question(s) recorded",
        "questions": fresh,
        "source_operation": source_operation,
    })
    return fresh


def resolve_unresolved_questions(
    lifecycle: "TaskLifecycle",
    run_id: str,
    *,
    question_ids: Optional[List[str]] = None,
    items: Optional[List[str]] = None,
    kinds: Optional[List[str]] = None,
    resolution: str,
) -> List[Dict[str, Any]]:
    """Mark matching OPEN questions resolved. The resolution text is
    required — an unexplained resolution cannot be recorded, because the
    audit must be able to say HOW each question settled. A resolved
    question never resurfaces in the open set."""
    if not str(resolution or "").strip():
        raise TaskLifecycleError(
            "resolving a question requires how it was resolved")
    record = lifecycle.get_task(run_id)
    if record is None:
        return []
    id_set = {str(q) for q in (question_ids or [])}
    item_set = {str(i) for i in (items or [])}
    kind_set = {str(k) for k in (kinds or [])}
    settled: List[Dict[str, Any]] = []
    for question in open_unresolved_questions(record):
        if id_set and question.get("question_id") not in id_set:
            continue
        if item_set and (question.get("item") or "") not in item_set:
            continue
        if kind_set and question.get("kind") not in kind_set:
            continue
        settled.append({
            "question_id": question.get("question_id"),
            "item": question.get("item") or "",
        })
    if not settled:
        return []
    lifecycle.apply_transition(run_id, {
        "kind": "record_unresolved",
        "requested_change": f"{len(settled)} question(s) resolved",
        "resolutions": [
            {"question_id": s["question_id"],
             "resolution": _bounded_text(resolution, 400)}
            for s in settled],
    })
    return settled


def record_denied_edit_attempt(
    lifecycle: "TaskLifecycle",
    run_id: Optional[str],
    requested_change: str,
    reason: str,
) -> Optional[Dict[str, Any]]:
    """Record an edit the authorization gate REFUSED (2026-10-04 reviewer
    correction 4): zero writes is the correct OUTCOME, but an attempted
    edit on a research-shaped ask is still a planning-quality failure
    worth recording. The operation ends ``cancelled`` — the effect did
    not happen — with the denial reason and the ask that prompted it,
    so the audit can distinguish 'nothing was attempted' from 'an edit
    was attempted and correctly refused'. The scope gate itself is NOT
    weakened; this only makes its decisions visible."""
    if not run_id:
        return None
    operation = lifecycle.create_operation(
        run_id, op_type="edit",
        requested_change=_bounded_text(requested_change, 500))
    lifecycle.transition_operation(
        run_id, operation["operation_id"], "cancelled")
    lifecycle.attach_operation_field(
        run_id, operation["operation_id"], "denied",
        {"reason": _bounded_text(reason, 300),
         "recorded": "attempted edit refused by the authorization gate"})
    return operation


def bump_question_attempts(
    lifecycle: "TaskLifecycle",
    run_id: str,
    question_ids: List[str],
) -> None:
    """Count one continuation attempt against each named open question —
    the bounded-attempt budget's ledger entry. Over-cap questions stop
    being selected by ``next_unfinished_work`` and are reported as
    exhausted instead."""
    ids = [str(i) for i in (question_ids or []) if str(i).strip()]
    if not ids:
        return
    lifecycle.apply_transition(run_id, {
        "kind": "record_unresolved",
        "requested_change": f"attempt counted on {len(ids)} question(s)",
        "attempts": [{"question_id": i, "increment": 1} for i in ids],
    })


def derive_read_questions(
    structured_result: Optional[Dict[str, Any]],
    freshness: Optional[Dict[str, Any]],
    *,
    bindings: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Derive the question adds and resolutions ONE read justifies.

    Dimensions stay separate (2026-10-04 reviewer correction #2): an
    item's identity match status describes MATCHING only. A 'single'
    match resolves a missing-evidence question for that item — it never
    resolves a freshness question or an owner decision. A freshness
    verdict resolves only verification questions. An owner-recorded
    binding resolves only the decision it settles. Nothing here asserts
    job completion; that is a separate judgment over all dimensions.

    ``freshness`` is the read lane's verdict dict (``status`` plus the
    stage-attributed ``refresh_outcome``); ``bindings`` are the
    workspace's user-asserted item bindings (owner decisions already
    settled by the owner's own earlier confirmation).
    """
    structured = structured_result if isinstance(
        structured_result, dict) else {}
    fresh = freshness if isinstance(freshness, dict) else {}
    questions: List[Dict[str, Any]] = []
    resolutions: List[Dict[str, Any]] = []
    bound_items = {str((b or {}).get("item") or "")
                   for b in (bindings or []) if isinstance(b, dict)}

    for target in (structured.get("targets") or []):
        if not isinstance(target, dict):
            continue
        item = str(target.get("item") or "").strip()
        identity = target.get("identity") or {}
        status = str(identity.get("status") or "")
        if not item or status not in ("single", "multiple", "none"):
            continue
        if status == "multiple":
            if item in bound_items:
                resolutions.append({
                    "items": [item], "kinds": ["business_decision"],
                    "resolution": "owner binding on file settles the pick",
                })
                continue
            questions.append({
                "item": item,
                "kind": "business_decision",
                "question": f"which {item} row/variant is the right one "
                            f"to use (the read matched more than one)",
                "evidence": _bounded_text(
                    identity.get("detail")
                    or "multiple candidate rows matched", 300),
            })
        elif status == "none":
            questions.append({
                "item": item,
                "kind": "missing_evidence",
                "question": f"no source on file carries {item}",
                "evidence": "the read ran and matched nothing for it",
                "next_action": f"search vendor correspondence and "
                               f"attachments for {item}",
            })
        elif status == "single":
            resolutions.append({
                "items": [item], "kinds": ["missing_evidence"],
                "resolution": "found on file by a completed read",
            })

    freshness_status = str(fresh.get("status") or "")
    if freshness_status:
        if freshness_status in ("refresh_failed", "unverified"):
            stage = str(((fresh.get("refresh_outcome") or {}).get(
                "stage")) or "unattributed")
            questions.append({
                "item": "",
                "kind": "verification",
                "question": "current-source verification did not "
                            "succeed",
                "evidence": f"freshness verdict {freshness_status} "
                            f"(stage: {stage})",
                "next_action": "retry live source verification",
            })
        elif freshness_status in ("refreshed", "current"):
            resolutions.append({
                "items": [], "kinds": ["verification"],
                "resolution": f"freshness verdict {freshness_status}",
            })
    return {"questions": questions, "resolutions": resolutions}


def record_read_outcome(
    lifecycle: "TaskLifecycle",
    run_id: Optional[str],
    operation_id: Optional[str],
    *,
    structured_result: Optional[Dict[str, Any]],
    freshness: Optional[Dict[str, Any]],
    execution: Optional[Dict[str, Any]] = None,
    bindings: Optional[List[Dict[str, Any]]] = None,
    extra_questions: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """The ONE settle-time call the read lanes make after
    ``finish_retrieval_turn``: derive what this read justifies, apply it,
    and return the open-work snapshot the reply's next steps and the
    completion check both read. Per-step failures are collected, not
    raised — the settle already happened; these are the ledger's
    bookkeeping, and the lanes log the errors."""
    if not run_id:
        return None
    # MIGRATION ON EVERY SETTLE (round 43): the historical attempt-budget
    # repair previously lived inside add_unresolved_questions — which a
    # settle with no derived questions never called, leaving the broken-
    # era exhaustion unrepairable exactly where no fresh evidence existed.
    try:
        migrate_attempt_budgets(lifecycle, run_id)
    except Exception as _mig_err:  # noqa: BLE001 — repair, not status
        logger.warning(
            "[job-work-ledger] attempt-budget migration skipped: %r",
            _mig_err)
    errors: List[str] = []
    if execution is not None and operation_id:
        try:
            lifecycle.attach_operation_field(
                run_id, operation_id, "execution",
                normalize_execution_facts(execution))
        except Exception as exc:  # noqa: BLE001 — facts are provenance
            errors.append(f"execution: {exc!r}")
    derived = derive_read_questions(
        structured_result, freshness, bindings=bindings)
    if extra_questions:
        derived["questions"] = list(
            derived["questions"] or []) + [
                q for q in extra_questions if isinstance(q, dict)]
    try:
        if derived["questions"]:
            add_unresolved_questions(
                lifecycle, run_id, derived["questions"],
                source_operation=operation_id)
    except Exception as exc:  # noqa: BLE001 — bookkeeping, not status
        errors.append(f"questions: {exc!r}")
    _freshness_questions: List[Dict[str, Any]] = []
    # COMPLETION RULE → RETIREMENT (round 45): an open question whose
    # item received an EXPLICIT status from a read_succeeded settle is
    # resolved — the targeted read executed and its evidence is on the
    # operation. Search success or a bare receipt resolves nothing
    # (only reads or explicit statuses do).
    if (execution is not None and operation_id
            and str((execution or {}).get("outcome") or "")
            == "read_succeeded"):
        # PER-ITEM EVIDENCE (round 53): only price-bearing statuses
        # resolve — "matched"/"single"/"confirmed" mean the item's own
        # value/price was read; "located" means the identity was found
        # WITHOUT its price (the cell read remains); anything else is not
        # evidence. A document-level receipt never retires every grouped
        # item.
        _RESOLVED_ITEM_STATUSES = {"matched", "single", "confirmed"}
        _read_items = {
            str(k) for k, v in
            ((execution or {}).get("items") or {}).items()
            if str(v or "").strip().lower() in _RESOLVED_ITEM_STATUSES}
        # ITEM-IDENTITY MATCH (round 47, live TK 1624): the workbook
        # reports the matched key ("1624") while the question carries the
        # fuller identity ("TK 1624") — exact-string matching left the
        # completed read unresolved. Normalized containment EITHER WAY
        # establishes it is the same item; unrelated strings still do not
        # resolve (an adjacent row's value must not retire another
        # item's action).
        def _norm_id(s: Any) -> str:
            return re.sub(r"[^a-z0-9]", "", str(s).lower())
        if _read_items:
            # CONTEXT + AMBIGUITY (round 48 reviewer): containment is a
            # PLAUSIBILITY heuristic valid only inside a verified read
            # context (the question's own next_action targets the document
            # this read executed against). Ambiguous candidates — two
            # question items containment-matching the same read key, or a
            # question matching two read keys — resolve NEITHER.
            _record_now = lifecycle.get_task(run_id)
            _q_open = [
                q for q in open_unresolved_questions(_record_now or {})
                if str(q.get("item") or "")
                and str(q.get("item") or "") not in _read_items]
            for _q in _q_open:
                _q_i = str(_q.get("item") or "")
                _qn = _norm_id(_q_i)
                if not _qn:
                    continue
                _hits = [
                    _r for _r in _read_items
                    if (_rn := _norm_id(_r)) and (
                        _qn in _rn or _rn in _qn)]
                if len(_hits) == 1 and not any(
                        _norm_id(str(o.get("item") or "")) and
                        _norm_id(str(o.get("item") or "")) != _qn and
                        (_norm_id(str(o.get("item") or "")) in _norm_id(
                            _hits[0])
                         or _norm_id(_hits[0]) in _norm_id(
                             str(o.get("item") or "")))
                        for o in _q_open):
                    _read_items.add(_q_i)
        if _read_items:
            # VERIFICATION-KIND ONLY: an owner DECISION is settled by the
            # owner, never by a read (a successful read must not become
            # automatic approval — reviewer round 45).
            # RESOLUTION SCOPE (round 47, reviewer semantic check): the
            # resolution records WHAT the read established. A saved-copy
            # lookup resolves the READ obligation (the cell/figure was
            # read) — it does NOT establish current-price verification,
            # and the resolution says so explicitly rather than letting
            # "verification-kind" absorb both meanings.
            _basis = str((execution or {}).get("served_basis") or "")
            _detail = ("read_succeeded with an explicit per-item status; "
                       "evidence on the operation")
            if _basis == "saved_copy":
                _detail += ("; served from the SAVED COPY — freshness "
                            "against the live source is NOT established")
            # READ-SHAPED ONLY (round 54): the retirement resolves
            # targeted-READ questions; the freshness successor's action
            # ("re-verify ... live source") closes only on live-source
            # verification, never on another saved-copy read.
            _read_shaped_ids = set()
            if operation_id:
                for q in open_unresolved_questions(
                        lifecycle.get_task(run_id) or {}):
                    if str(q.get("next_action") or "").lower().startswith(
                            "read "):
                        _read_shaped_ids.add(str(q.get("question_id")))
            if _read_shaped_ids:
                derived["resolutions"].append({
                    "items": sorted(_read_items),
                    "kinds": ["verification"],
                    "question_ids": sorted(_read_shaped_ids),
                    "resolution": {
                        "how": "targeted read executed",
                        "basis": _basis or None,
                        "detail": _detail,
                    },
                })
            # FRESHNESS IS AN OBLIGATION ONLY WHEN THE USER ASKED FOR
            # CURRENT/LIVE STATE. A saved-copy read of an uploaded snapshot
            # assessed AS THAT VERSION is a complete read of the requested
            # version; inventing "re-verify against the live source" work
            # for it turns every snapshot assessment into an unrequested
            # live job. Genuine refresh/compare asks still carry an explicit
            # freshness verdict (or freshness_requested), so their successor
            # stays open. DEFERRED past the resolution loop so the
            # item-scoped resolution cannot consume it.
            _freshness_was_requested = bool(
                (execution or {}).get("freshness_requested")
                or (execution or {}).get("freshness_status"))
            if _basis == "saved_copy" and _freshness_was_requested:
                _freshness_questions.extend({
                    "item": _it,
                    "kind": "verification",
                    "question": (
                        f"{_it}: saved-copy value read; freshness "
                        "against the live source unverified"),
                    "evidence": (
                        "served_basis=saved_copy; the copy's save "
                        "date bounds the claim"),
                    "next_action": (
                        f"re-verify {_it} against the live source "
                        "when access is available"),
                } for _it in sorted(_read_items))
    for resolution in derived["resolutions"]:
        try:
            resolve_unresolved_questions(
                lifecycle, run_id,
                items=resolution.get("items") or None,
                kinds=resolution.get("kinds") or None,
                resolution=resolution["resolution"],
                question_ids=resolution.get("question_ids") or None)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"resolution: {exc!r}")
            break
    if _freshness_questions:
        try:
            add_unresolved_questions(
                lifecycle, run_id, _freshness_questions,
                source_operation=operation_id)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"freshness: {exc!r}")
    record = lifecycle.get_task(run_id)
    work = next_unfinished_work(record or {})
    if errors:
        work["ledger_errors"] = errors
    # INSPECTION SURFACE (2026-10-04 audit request): one INFO line per
    # settle so live ledger engagement is observable from the log alone
    # — the settle arms log failures only, and nothing else exposes the
    # durable state. Identifiers and counts, never contents: question
    # ids bind to GET /api/chat/task/{session_id} for detail.
    logger.info(
        "[job-work-ledger] settled run=%s op=%s added=%d resolved_total=%d "
        "open(actions=%d owner=%d exhausted=%d)",
        str(run_id)[:8], str(operation_id or "-")[:8],
        len(derived.get("questions") or []),
        _resolved_count(lifecycle, run_id),
        len(work.get("actions") or []),
        len(work.get("owner_decisions") or []),
        len(work.get("exhausted") or []),
    )
    return work


def _resolved_count(lifecycle: "TaskLifecycle", run_id: str) -> int:
    """Resolved entries on the current revision (audit counter for the
    settle log line)."""
    try:
        record = lifecycle.get_task(run_id) or {}
        entries = (record.get("task_revision") or {}).get(
            "unresolved") or []
        return sum(1 for e in entries
                   if isinstance(e, dict) and e.get("status") == "resolved")
    except Exception:  # noqa: BLE001 — counter only
        return 0


def task_snapshot(record: Dict[str, Any]) -> Dict[str, Any]:
    """The read-only inspection projection of one task record
    (2026-10-04 audit request): the durable job state a reviewer or
    acceptance gate needs — open work, operation outcomes with their
    execution facts, authorization scope — WITHOUT raw revision payload
    duplication. Bounded fields only; entries were bounded at write
    time; statuses and stages, never tokens or document contents."""
    if not isinstance(record, dict) or not record.get("task_revision"):
        return {"task": None}
    revision = record.get("task_revision") or {}
    operations = []
    for op in (record.get("operations") or []):
        if not isinstance(op, dict):
            continue
        operations.append({
            "operation_id": op.get("operation_id"),
            "type": op.get("operation_type"),
            "status": op.get("status"),
            "requested_change": op.get("requested_change"),
            "execution": op.get("execution"),
            "denied": op.get("denied"),
            "needs_reconciliation": bool(op.get("needs_reconciliation")),
            "idempotency_key": op.get("idempotency_key"),
        })
    provenance = revision.get("provenance") or {}
    return {
        "run_id": record.get("run_id"),
        "conversation_id": record.get("conversation_id"),
        "canvas_id": provenance.get("canvas_id"),
        "run_status": record.get("run_status"),
        "task_version": record.get("task_version"),
        "revision": revision.get("revision"),
        "goal_text": revision.get("goal_text"),
        "entities": [e.get("id") for e in (
            revision.get("entities") or []) if isinstance(e, dict)],
        "requested_fields": revision.get("requested_fields"),
        "authorized_actions": revision.get("authorized_actions"),
        "authorization": revision.get("authorization") or "read_only",
        "open_questions": open_unresolved_questions(record),
        "resolved_question_count": sum(
            1 for e in (revision.get("unresolved") or [])
            if isinstance(e, dict) and e.get("status") == "resolved"),
        "next_work": next_unfinished_work(record),
        "assignment": (
            (record.get("assignment") or {}).get("assignment_id")
            if isinstance(record.get("assignment"), dict) else None),
        "assignment_status": (
            (record.get("assignment") or {}).get("status")
            if isinstance(record.get("assignment"), dict) else None),
        "operations": operations,
    }


@_guarded
def record_retrieval_turn(
    lifecycle: "TaskLifecycle",
    session: Dict[str, Any],
    conversation_id: str,
    message: str,
    structured_result: Optional[Dict[str, Any]],
    execution_id: Optional[str],
    complete: bool,
) -> Optional[str]:
    """Record one retrieval turn on the conversation's task.

    Convenience wrapper over ``begin_retrieval_turn`` +
    ``finish_retrieval_turn`` for callers whose execution already
    happened (tests, compat paths). Live lanes prefer the split form
    so the intention is durable before the tools run. First retrieval
    creates the task (revision 1) with the requested items as
    entities; later retrievals apply ``research_and_present``
    (revision +1, never a history union). Either way a new ``retrieve``
    operation is opened and moved to ``applied`` (complete, with the
    evidence revision) or left ``running``. The run id is stowed on the
    session as ``_task_run_id``. Returns the run id, or None when there
    is no structured result to record.
    """
    structured_result = structured_result or {}
    items = list(structured_result.get("requested_items") or [])
    if not items:
        return None
    run_id, operation_id = begin_retrieval_turn(
        lifecycle, session, conversation_id, message, execution_id,
        items=items,
        requested_fields=list(
            structured_result.get("requested_fields") or []))
    return finish_retrieval_turn(
        lifecycle, run_id, operation_id, structured_result,
        execution_id, complete)


@_guarded
def record_presentation_turn(
    lifecycle: "TaskLifecycle",
    session: Dict[str, Any],
    conversation_id: str,
    message: str,
    style: Optional[str] = None,
    field: Optional[str] = None,
    requested_fields: Optional[List[str]] = None,
) -> Optional[str]:
    """Record one formatting follow-up: a ``change_presentation``
    transition on the conversation's task, zero retrieval. When the turn
    also selects a field, a ``revise_fields`` transition narrows the
    requested fields so later renders re-select from retained evidence
    instead of re-reading. Returns the run id, or None when the
    conversation has no task to continue."""
    run_id = (session or {}).get("_task_run_id")
    if not run_id:
        record = lifecycle.find_active_task(conversation_id)
        if record is None:
            return None
        run_id = record["run_id"]
        if isinstance(session, dict):
            session["_task_run_id"] = run_id
    # Pre-execution gate: a halted line of work cannot be re-presented.
    check_turn_authorization(lifecycle, run_id, "present")
    lifecycle.apply_transition(run_id, {
        "kind": "change_presentation",
        "requested_change": _bounded_text(message, 500),
        "output_preferences": {"style": style or "default",
                               "field": field},
    })
    if requested_fields is not None:
        lifecycle.apply_transition(run_id, {
            "kind": "revise_fields",
            "requested_change": _bounded_text(message, 500),
            "requested_fields": list(requested_fields),
        })
    return run_id


@_guarded
def cancel_task(
    lifecycle: "TaskLifecycle",
    session: Dict[str, Any],
    conversation_id: str,
    message: str,
) -> Optional[str]:
    """Apply the ``cancel`` transition to the conversation's active task
    (a halt turn ends the line of work; completed operations are
    reported, outstanding ones marked cancelled). Returns the run id,
    or None when there is no task to stop."""
    run_id = (session or {}).get("_task_run_id")
    record = None
    if run_id:
        try:
            record = lifecycle.get_task(run_id)
        except Exception:
            record = None
    if record is None:
        record = lifecycle.find_active_task(conversation_id)
    if record is None:
        return None
    run_id = record["run_id"]
    lifecycle.apply_transition(run_id, {
        "kind": "cancel",
        "requested_change": _bounded_text(message, 500),
    })
    if isinstance(session, dict):
        session["_task_run_id"] = run_id
    return run_id


@_guarded
def begin_edit_turn(
    lifecycle: "TaskLifecycle",
    session: Dict[str, Any],
    conversation_id: str,
    message: str,
    execution_id: Optional[str],
    idempotency_key: Optional[str] = None,
    *,
    scope_grant: Optional[Dict[str, str]] = None,
    agent_id: Optional[str] = None,
) -> tuple:
    """Reserve a canvas ``edit`` before the mutation happens (Step 2).

    Mirrors ``begin_retrieval_turn`` for the mutating lane: the task is
    resolved (created on first contact), the ``edit`` action is checked
    against the current revision, and a ``pending`` operation is opened —
    so a crash between reservation and mutation leaves a durable pending
    operation rather than an unrecorded change.

    When the task's scope does not yet name ``edit``, a caller's
    ``scope_grant`` (``granted_by_message`` + ``validator``) may widen it
    through ``expand_task_scope``, which persists the grant as a revision
    BEFORE the operation is created. An empty scope is never widened on
    the caller's say-so alone: without the user's own request text and a
    named validator the gate denies.

    Returns ``(run_id, operation_id)``.
    """
    run_id, _, _ = _resolve_or_create(
        lifecycle, session, conversation_id, message,
        agent_id=agent_id)
    try:
        check_turn_authorization(lifecycle, run_id, "edit")
    except TaskAuthorizationError:
        grant = scope_grant or {}
        if not (grant.get("granted_by_message")
                and grant.get("validator")):
            raise
        expand_task_scope(
            lifecycle, run_id, "edit",
            granted_by_message=grant.get("granted_by_message") or "",
            validator=grant.get("validator") or "",
            context=grant.get("context"))
        check_turn_authorization(lifecycle, run_id, "edit")
    operation = lifecycle.create_operation(
        run_id, op_type="edit",
        requested_change=_bounded_text(message, 500),
        idempotency_key=idempotency_key or execution_id)
    # Reserve the RECORD, then win the right to perform its EFFECT. The
    # replayed key above can hand two callers the same operation id; only
    # one of them may mutate.
    claim = lifecycle.claim_execution(
        run_id, operation["operation_id"], execution_id=execution_id)
    if not claim.get("granted"):
        if claim.get("status") == "uncertain":
            raise OperationExecutionClaimed(
                f"operation {operation['operation_id']} has an UNKNOWN "
                f"outcome and needs reconciliation; it must not be "
                f"repeated until durable evidence settles it")
        raise OperationExecutionClaimed(
            f"operation {operation['operation_id']} is "
            f"{claim.get('status')}, held by another caller; this caller "
            f"must wait or replay rather than mutate again")
    return run_id, operation["operation_id"]


def finish_edit_turn(
    lifecycle: "TaskLifecycle",
    run_id: Optional[str],
    operation_id: Optional[str],
    execution_id: Optional[str],
    *,
    updated: bool,
    needs_review: bool,
    success: bool,
    invalidated_evidence_ids: Optional[List[str]] = None,
) -> Optional[str]:
    """Settle a reserved canvas edit after the mutation (Step 2).

    Declined edits (``updated`` False) record nothing further — the turn
    falls through to other lanes, which own the turn and its records.
    Status mapping: failed when the turn did not succeed,
    awaiting_approval for learning-mode/pending-review drafts, applied
    otherwise. ``invalidated_evidence_ids`` names revision evidence this
    edit supersedes (a correction invalidates what it replaces); the names
    ride the OPERATION record only, so revision evidence is never
    rewritten and the audit trail stays intact.
    """
    if not run_id or not operation_id or not updated:
        if run_id and operation_id and not updated:
            # The operation was reserved and its execution claimed, but
            # the lane declined — so NO effect happened. Release the claim
            # rather than leaving an operation running forever.
            try:
                lifecycle.cancel_operation(run_id, operation_id)
            except Exception:
                pass
        return None
    if invalidated_evidence_ids:
        try:
            lifecycle.attach_operation_field(
                run_id, operation_id, "invalidated_evidence_ids",
                list(invalidated_evidence_ids))
        except Exception:
            pass
    # The execution claim already moved the operation to running; settle
    # it from wherever it actually is rather than re-transitioning.
    to_status = ("failed" if not success
                 else "awaiting_approval" if needs_review else "applied")
    current = next(
        (op.get("status") for op in
         (lifecycle.get_task(run_id) or {}).get("operations") or []
         if op.get("operation_id") == operation_id), None)
    if current == to_status:
        return run_id
    lifecycle.transition_operation(
        run_id, operation_id, to_status, execution_id=execution_id)
    return run_id


def record_edit_turn(
    lifecycle: "TaskLifecycle",
    session: Dict[str, Any],
    conversation_id: str,
    message: str,
    execution_id: Optional[str],
    *,
    updated: bool,
    needs_review: bool,
    success: bool,
    idempotency_key: Optional[str] = None,
    invalidated_evidence_ids: Optional[List[str]] = None,
    scope_grant: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    """Record one handled canvas edit as an ``edit`` operation.

    Declined edits (``updated`` False) record nothing — the turn falls
    through to other lanes, which own the turn and its records. A
    cancelled task is terminal: the edit starts a new task. Status
    mapping: failed when the turn did not succeed, awaiting_approval
    for learning-mode/pending-review drafts, applied otherwise. The
    run id is stowed on the session as ``_task_run_id``.

    ``invalidated_evidence_ids`` names revision evidence this edit
    supersedes (a correction invalidates what it replaces). The names
    ride the OPERATION record only — revision evidence is never
    rewritten, so the audit trail stays intact. Callers that cannot
    map an edit to evidence ids pass nothing; a future
    canvas-correction producer (human PUT after an agent draft) will
    supply them from the canvas diff.
    """
    if not updated:
        return None
    run_id, operation_id = begin_edit_turn(
        lifecycle, session, conversation_id, message, execution_id,
        idempotency_key=idempotency_key, scope_grant=scope_grant)
    return finish_edit_turn(
        lifecycle, run_id, operation_id, execution_id,
        updated=updated, needs_review=needs_review, success=success,
        invalidated_evidence_ids=invalidated_evidence_ids)
