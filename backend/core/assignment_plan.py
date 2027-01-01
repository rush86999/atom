"""Durable assignment plan — pure schema and state helpers.

An assignment is the employee's persisted line of work: the accepted
objective, the governing teaching snapshot, required deliverables, the
authorized sources/actions, and a dependency-ordered step plan. It lives
beside the task revision and operation list in the existing GoalRun
``task_lifecycle`` record. There is no second workflow engine here.

Domain independence is a hard contract: this module knows only opaque
labels ("item", "field", "source", "deliverable"), never business
vocabulary. A step's operation type is one of the lifecycle's supported
operation classes; the concrete work is supplied by a registered adapter.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from core.assignment_readiness import (
    evaluate_step_readiness,
    normalize_facts,
    normalize_requirements,
)
from core.employee_business_outcomes import (
    business_requirement_views,
    normalize_business_requirements,
)
from core.task_lifecycle import OPERATION_TYPES, TaskLifecycleError

ASSIGNMENT_SCHEMA_VERSION = 1
FINGERPRINT_VERSION = 2
FINGERPRINT_MAX_BYTES = 1024 * 1024
FINGERPRINT_MAX_DEPTH = 32
FINGERPRINT_MAX_ITEMS = 10000
FINGERPRINT_MAX_STRING = 100000

ASSIGNMENT_STATES = (
    "planned",
    "running",
    "waiting",
    "blocked",
    "partial",
    "completed",
    "failed",
    "cancelled",
)

#: A step's plan state. Effect truth still lives on the operation record;
#: these states describe whether the PLAN has finished with the step.
STEP_STATUSES = (
    "pending",
    "running",
    "waiting",
    "awaiting_approval",
    "applied",
    "failed",
    "uncertain",
    "cancelled",
    "superseded",
    "skipped",
)

TERMINAL_STEP_STATUSES = frozenset({
    "applied", "failed", "cancelled", "superseded", "skipped", "uncertain",
})

TERMINAL_ASSIGNMENT_STATES = frozenset({
    "completed", "failed", "cancelled",
})

_ADAPTER_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,80}$")
_GAP_KINDS = ("business_decision", "verification", "missing_evidence")

_OUTPUT_TYPE_ALIASES = {
    "document": "document",
    "spreadsheet": "spreadsheet",
    "presentation": "presentation",
    "email": "email",
    "email_draft": "email",
}
_OUTPUT_TYPE_BY_ADAPTER = {
    "artifact.document": "document",
    "artifact.spreadsheet": "spreadsheet",
    "artifact.presentation": "presentation",
    "email.draft": "email",
    "email.send_outlook": "email",
    "assignment.controlled_outbox": "email",
}


def normalize_output_type(value: Any) -> str:
    """Canonical output type used as the key in ``output_format_by_type``."""
    key = str(value or "").strip().lower()
    return _OUTPUT_TYPE_ALIASES.get(key, key)


def output_type_for_adapter(adapter: Any) -> str:
    """Map one registered output adapter to its canonical output type."""
    return _OUTPUT_TYPE_BY_ADAPTER.get(str(adapter or "").strip(), "")


def select_output_format(
    teaching: Any,
    output_type: Any = None,
    *,
    adapter: Any = None,
    kind: Any = None,
) -> Dict[str, Any]:
    """Select one output's pinned format, with legacy flat fallback.

    A key that is PRESENT in ``output_format_by_type`` is authoritative even
    when its value is empty: an output with no teaching must not inherit
    another output's requirements through the legacy flattened field. Legacy
    snapshots (and a type absent from an older partial map) keep reading the
    historical flat ``output_requirements``/``artifact_requirements`` fields.
    """
    snapshot = teaching if isinstance(teaching, Mapping) else {}
    requested = output_type if output_type not in (None, "") else (
        kind if kind not in (None, "") else output_type_for_adapter(adapter))
    key = normalize_output_type(requested)
    by_type = snapshot.get("output_format_by_type")
    if key and isinstance(by_type, Mapping):
        matched = False
        selected: Any = None
        if key in by_type:
            matched, selected = True, by_type.get(key)
        else:
            for raw_key, value in by_type.items():
                if normalize_output_type(raw_key) == key:
                    matched, selected = True, value
                    break
        if matched:
            return dict(selected) if isinstance(selected, Mapping) else {}
    for legacy_key in ("output_requirements", "artifact_requirements"):
        value = snapshot.get(legacy_key)
        if isinstance(value, Mapping) and value:
            return dict(value)
    return {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bounded(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _server_workload_scope(value: Any) -> Any:
    """Accept only server-composed workload identity material on the plan.

    The canonical reducer has already run in the server-owned writer
    (``canvas_capability_service.registered_workload_scope``); this guard
    keeps a malformed or empty value off the durable plan instead of
    persisting something the resolver would misread. A mapping scope and a
    nonblank string scope are the two durable shapes.
    """
    if isinstance(value, dict) and value:
        return copy.deepcopy(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _json_safe(value: Any, *, depth: int = 0) -> Any:
    """Bound and JSON-safe a caller value. No semantic rewriting."""
    if depth > 4:
        return "…"
    if isinstance(value, dict):
        return {str(k)[:80]: _json_safe(v, depth=depth + 1)
                for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v, depth=depth + 1) for v in list(value)[:40]]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)[:1000]


def _validate_fingerprint_value(value: Any, *, depth: int = 0) -> None:
    """Validate the COMPLETE identity representation.

    Fingerprints are identity, not diagnostics. They reject unsupported or
    oversized input rather than hashing a truncated projection; otherwise two
    materially different snapshots can share a revision.
    """
    if depth > FINGERPRINT_MAX_DEPTH:
        raise ValueError("fingerprint value nesting is too deep")
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, str):
        if len(value) > FINGERPRINT_MAX_STRING:
            raise ValueError("fingerprint string exceeds the identity limit")
        return
    if isinstance(value, (list, tuple)):
        if len(value) > FINGERPRINT_MAX_ITEMS:
            raise ValueError("fingerprint list exceeds the identity limit")
        for item in value:
            _validate_fingerprint_value(item, depth=depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > FINGERPRINT_MAX_ITEMS:
            raise ValueError("fingerprint object exceeds the identity limit")
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError(
                    "fingerprint keys must be non-empty strings")
            _validate_fingerprint_value(item, depth=depth + 1)
        return
    raise ValueError(
        f"unsupported fingerprint value type {type(value).__name__}")


def canonical_sha256(value: Any, *, version: int = FINGERPRINT_VERSION) -> str:
    """Deterministic identity hash.

    Version 2 hashes the complete validated representation; unsupported or
    oversized values raise. Version 1 is retained only to read/verify stored
    fingerprints written before this slice; new identity data uses v2.
    """
    if version == 1:
        payload = _json_safe(value)
    elif version == FINGERPRINT_VERSION:
        _validate_fingerprint_value(value)
        payload = value
    else:
        raise ValueError(f"unsupported fingerprint version {version}")
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=None,
    )
    if len(blob.encode("utf-8")) > FINGERPRINT_MAX_BYTES:
        raise ValueError("fingerprint representation exceeds 1 MiB")
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _clean_list(value: Any, *, limit: int = 40, text_limit: int = 200) -> List[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    out: List[str] = []
    for item in value:
        text = _bounded(item, text_limit).strip()
        if text and text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _clean_dict(value: Any, *, limit: int = 60) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return _json_safe(dict(list(value.items())[:limit]))


STEP_INPUT_MAX_STRING_BYTES = 20_000
STEP_INPUT_MAX_KEY_CHARS = 200
STEP_INPUT_MAX_ITEMS = 10_000
STEP_INPUT_MAX_DEPTH = 20
STEP_INPUT_MAX_BYTES = 1024 * 1024


class StepInputError(TaskLifecycleError):
    """An executable step input exceeds a declared size/shape boundary."""


def _clean_step_inputs(value: Any, *, depth: int = 0) -> Any:
    """Validate and preserve executable inputs exactly.

    ``_json_safe`` keeps diagnostics compact (1,000 chars) and truncates
    collections. Step inputs are executable payloads: an outbound body plus a
    stored signature can exceed that, and silently shortening it would make
    the durable operation binding differ from the bytes the adapter sends.
    This cleaner never truncates. It rejects an unsupported size or shape with
    ``StepInputError`` before a run is created. The 20,000-byte string bound
    sits inside the operation binding's 32 KiB limit.
    """
    if depth > STEP_INPUT_MAX_DEPTH:
        raise StepInputError(
            f"step input nesting exceeds {STEP_INPUT_MAX_DEPTH} levels")
    if isinstance(value, dict):
        if len(value) > STEP_INPUT_MAX_ITEMS:
            raise StepInputError(
                f"step input object exceeds {STEP_INPUT_MAX_ITEMS} keys")
        cleaned = {}
        for key, item in value.items():
            key_text = str(key)
            if len(key_text) > STEP_INPUT_MAX_KEY_CHARS:
                raise StepInputError(
                    f"step input key exceeds {STEP_INPUT_MAX_KEY_CHARS} characters")
            cleaned[key_text] = _clean_step_inputs(item, depth=depth + 1)
        return cleaned
    if isinstance(value, (list, tuple)):
        if len(value) > STEP_INPUT_MAX_ITEMS:
            raise StepInputError(
                f"step input list exceeds {STEP_INPUT_MAX_ITEMS} items")
        return [_clean_step_inputs(item, depth=depth + 1) for item in value]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    encoded = text.encode("utf-8")
    if len(encoded) > STEP_INPUT_MAX_STRING_BYTES:
        raise StepInputError(
            "step input string exceeds "
            f"{STEP_INPUT_MAX_STRING_BYTES} UTF-8 bytes")
    return text


def _validated_step_inputs(value: Any) -> Dict[str, Any]:
    if value is None:
        return {}
    cleaned = _clean_step_inputs(value)
    if not isinstance(cleaned, dict):
        raise StepInputError("step inputs must be an object")
    encoded = json.dumps(
        cleaned, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, default=str).encode("utf-8")
    if len(encoded) > STEP_INPUT_MAX_BYTES:
        raise StepInputError(
            f"step inputs exceed {STEP_INPUT_MAX_BYTES} UTF-8 bytes")
    return cleaned


def new_teaching_snapshot(
    *,
    revision: str = "",
    effective_lesson_ids: Optional[Sequence[Dict[str, Any]]] = None,
    applicable_conditions: Optional[Dict[str, Any]] = None,
    matched_context: Optional[Dict[str, Any]] = None,
    unresolved_conditions: Optional[Sequence[Dict[str, Any]]] = None,
    conflicting_conditions: Optional[Sequence[Dict[str, Any]]] = None,
    field_mappings: Optional[Sequence[Dict[str, Any]]] = None,
    source_versions: Optional[Dict[str, Any]] = None,
    output_requirements: Optional[Dict[str, Any]] = None,
    output_format_by_type: Optional[Dict[str, Any]] = None,
    decision_schema: Optional[Sequence[Dict[str, Any]]] = None,
    artifact_requirements: Optional[Dict[str, Any]] = None,
    captured_at: Optional[str] = None,
) -> Dict[str, Any]:
    """One immutable execution-bound snapshot.

    Every downstream phase (generation, validation, rendering, approval and
    persistence) receives THIS object. It is stored on the assignment and is
    never re-resolved midway through execution.
    """
    snapshot = {
        "revision": _bounded(revision, 80),
        "effective_lesson_ids": [
            _clean_dict(item) for item in (effective_lesson_ids or [])
            if isinstance(item, dict)
        ][:40],
        "applicable_conditions": _clean_dict(applicable_conditions),
        "matched_context": _clean_dict(matched_context),
        "unresolved_conditions": [
            _clean_dict(item) for item in (unresolved_conditions or [])
            if isinstance(item, dict)
        ][:20],
        "conflicting_conditions": [
            _clean_dict(item) for item in (conflicting_conditions or [])
            if isinstance(item, dict)
        ][:20],
        "field_mappings": [
            _clean_dict(item) for item in (field_mappings or [])
            if isinstance(item, dict)
        ][:40],
        "source_versions": _clean_dict(source_versions),
        "output_requirements": _clean_dict(output_requirements),
        "output_format_by_type": {
            str(key): _clean_dict(value)
            for key, value in list(
                (output_format_by_type
                 if isinstance(output_format_by_type, Mapping) else {}).items())[:40]
            if str(key)
        },
        "decision_schema": [
            _clean_dict(item) for item in (decision_schema or [])
            if isinstance(item, dict)
        ][:40],
        "artifact_requirements": _clean_dict(artifact_requirements),
        "captured_at": captured_at or _utc_now_iso(),
        "fingerprint_version": FINGERPRINT_VERSION,
    }
    snapshot["fingerprint"] = canonical_sha256(snapshot)[:32]
    return snapshot


def new_step(
    *,
    step_id: Optional[str] = None,
    title: str,
    operation_type: str,
    adapter: str,
    depends_on: Optional[Sequence[str]] = None,
    inputs: Optional[Dict[str, Any]] = None,
    instruction: str = "",
    required: bool = True,
    effect: str = "local",
    approval_required: bool = False,
    approval_purpose: str = "",
    standing_authorization: str = "",
    max_attempts: int = 3,
    invalidate_on_revision_change: bool = True,
    requires: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build one dependency-ordered step.

    ``effect`` is a technical classification only: ``read_only`` (no
    external mutation), ``local`` (writes a local artifact/draft) or
    ``external`` (an outbound/third-party effect). Approval is demanded for
    effects the caller declares, never inferred from an adapter name.
    """
    op_type = str(operation_type or "").strip()
    if op_type not in OPERATION_TYPES:
        raise TaskLifecycleError(f"unsupported operation type '{op_type}'")
    adapter_name = str(adapter or "").strip()
    if not _ADAPTER_RE.match(adapter_name):
        raise TaskLifecycleError(f"invalid adapter name '{adapter_name}'")
    if effect not in ("read_only", "local", "external"):
        raise TaskLifecycleError(f"unknown effect class '{effect}'")
    identifier = str(step_id or f"step-{uuid.uuid4().hex[:12]}")
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,80}$", identifier):
        raise TaskLifecycleError(f"invalid step id '{identifier}'")
    title = _bounded(title, 200).strip()
    if not title:
        raise TaskLifecycleError("a step requires a title")
    return {
        "step_id": identifier,
        "title": title,
        "operation_type": op_type,
        "adapter": adapter_name,
        "depends_on": _clean_list(depends_on, limit=40, text_limit=80),
        "inputs": _validated_step_inputs(inputs),
        "instruction": _bounded(instruction, 4000),
        "required": bool(required),
        "effect": effect,
        "approval": {
            "required": bool(approval_required),
            "purpose": _bounded(approval_purpose, 300),
        },
        "standing_authorization": _bounded(
            standing_authorization, 120) or None,
        "max_attempts": max(1, min(int(max_attempts or 3), 10)),
        "invalidate_on_revision_change": bool(
            invalidate_on_revision_change),
        "requires": normalize_requirements(requires or []),
        "status": "pending",
        "operation_id": None,
        "attempts": 0,
        "result": None,
        "evidence_refs": [],
        "gap_ids": [],
        "artifact_revision": None,
        "prior_results": [],
        "created_at": _utc_now_iso(),
        "updated_at": _utc_now_iso(),
    }


def new_deliverable(
    *,
    deliverable_id: Optional[str] = None,
    kind: str,
    description: str = "",
    required: bool = True,
    step_id: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "deliverable_id": str(
            deliverable_id or f"del-{uuid.uuid4().hex[:10]}"),
        "kind": _bounded(kind, 80).strip(),
        "description": _bounded(description, 500),
        "required": bool(required),
        "step_id": _bounded(step_id, 80) or None,
        "status": "pending",
        "artifact_revision": None,
        "artifact_path": None,
        "sha256": None,
    }


def normalize_standing_authority(
    raw: Any,
    *,
    granted_by: str = "",
    now: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Validate one EXPLICIT, bounded standing-authority grant.

    The grant is deliberately narrow: it can only cover external ``outbound``
    effects, it must name the recipients it covers, and it has a hard effect
    count. A model or planner cannot invent it; the route accepts it only from
    the authenticated user's explicit request.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TaskLifecycleError("standing_authority must be an object")
    actions = sorted({
        str(item).strip().lower() for item in (raw.get("actions") or [])
        if str(item).strip()
    })
    if not actions or set(actions) - {"outbound"}:
        raise TaskLifecycleError(
            "standing_authority supports only the 'outbound' action")
    try:
        max_effects = int(raw.get("max_effects") or 0)
    except (TypeError, ValueError):
        raise TaskLifecycleError(
            "standing_authority.max_effects must be an integer")
    if max_effects < 1 or max_effects > 20:
        raise TaskLifecycleError(
            "standing_authority.max_effects must be between 1 and 20")
    recipients = sorted({
        str(item).strip().lower() for item in (raw.get("recipients") or [])
        if str(item).strip()
    })
    if "outbound" in actions and not recipients:
        raise TaskLifecycleError(
            "outbound standing_authority must name the recipients it covers")
    if len(recipients) > 20:
        raise TaskLifecycleError(
            "standing_authority covers at most 20 recipients")
    expires_at = str(raw.get("expires_at") or "").strip() or None
    if expires_at:
        try:
            datetime.fromisoformat(expires_at)
        except ValueError:
            raise TaskLifecycleError(
                "standing_authority.expires_at must be an ISO timestamp")
    return {
        "grant_id": str(
            raw.get("grant_id") or f"sga-{uuid.uuid4().hex[:16]}"),
        "actions": actions,
        "max_effects": max_effects,
        "used_effects": 0,
        "recipients": recipients,
        "expires_at": expires_at,
        "granted_by": str(granted_by or raw.get("granted_by") or ""),
        "granted_at": str(now or raw.get("granted_at") or _utc_now_iso()),
        "status": "active",
        "usage": [],
    }


def new_assignment(
    *,
    objective: str,
    employee_id: str = "",
    workspace_id: str = "",
    tenant_id: str = "",
    teaching_snapshot: Optional[Dict[str, Any]] = None,
    steps: Optional[Sequence[Dict[str, Any]]] = None,
    deliverables: Optional[Sequence[Dict[str, Any]]] = None,
    sources: Optional[Sequence[Dict[str, Any]]] = None,
    authorized_actions: Optional[Sequence[str]] = None,
    approval_policy: Optional[Dict[str, Any]] = None,
    completion_criteria: Optional[Sequence[Dict[str, Any]]] = None,
    budget: Optional[Dict[str, Any]] = None,
    provenance: Optional[Dict[str, Any]] = None,
    assignment_id: Optional[str] = None,
    standing_authority: Optional[Dict[str, Any]] = None,
    facts: Optional[Sequence[Dict[str, Any]]] = None,
    business_requirements: Optional[Sequence[Dict[str, Any]]] = None,
    workload_scope: Optional[Any] = None,
) -> Dict[str, Any]:
    objective_text = _bounded(objective, 4000).strip()
    if not objective_text:
        raise TaskLifecycleError("an assignment requires an objective")
    raw_budget = dict(budget or {})
    cost_mode = str(raw_budget.get("cost_mode") or "hard").lower()
    soft_limit_by = str(
        raw_budget.get("soft_limit_authorized_by") or "").strip()
    if cost_mode not in ("hard", "soft") or (
            cost_mode == "soft" and not soft_limit_by):
        cost_mode = "hard"
    assignment = {
        "schema_version": ASSIGNMENT_SCHEMA_VERSION,
        "assignment_id": str(
            assignment_id or f"asg-{uuid.uuid4().hex[:16]}"),
        "objective": objective_text,
        "employee_id": _bounded(employee_id, 120) or None,
        "workspace_id": _bounded(workspace_id, 120) or None,
        "tenant_id": _bounded(tenant_id, 120) or None,
        "plan_revision": 1,
        "status": "planned",
        "teaching_snapshot": copy.deepcopy(
            teaching_snapshot or new_teaching_snapshot()),
        "steps": [copy.deepcopy(step) for step in (steps or [])],
        "deliverables": [copy.deepcopy(item) for item in (deliverables or [])],
        "sources": [
            _clean_dict(item) for item in (sources or [])
            if isinstance(item, dict)
        ][:60],
        "authorized_actions": _clean_list(
            authorized_actions, limit=40, text_limit=120),
        "standing_authority": (
            copy.deepcopy(standing_authority)
            if isinstance(standing_authority, dict) else None),
        "approval_policy": _clean_dict(approval_policy),
        "completion_criteria": [
            _clean_dict(item) for item in (completion_criteria or [])
            if isinstance(item, dict)
        ][:40],
        "facts": normalize_facts(facts or []),
        "business_requirements": normalize_business_requirements(
            business_requirements or []),
        # Server-owned workload identity, written ONLY by the server's own
        # composition path (e.g. a registered repeat-task lookup). It is the
        # durable field the repeat-task route resolver reads; caller payload
        # can never set it because no request field reaches this argument.
        "workload_scope": _server_workload_scope(workload_scope),
        "budget": {
            "max_steps": max(1, min(int(
                (budget or {}).get("max_steps") or 40), 200)),
            "max_attempts_per_step": max(1, min(int(
                (budget or {}).get("max_attempts_per_step") or 3), 10)),
            "max_wall_seconds": max(1.0, float(
                (budget or {}).get("max_wall_seconds") or 3600.0)),
            "max_cost_usd": max(0.0, float(
                (budget or {}).get("max_cost_usd") or 0.0)),
            "deadline": str(
                (budget or {}).get("deadline") or "").strip() or None,
            "cost_mode": cost_mode,
            "soft_limit_authorized_by": soft_limit_by or None,
            "reserved_cost_usd": 0.0,
            "cost_reservations": [],
            "cost_overrun_usd": 0.0,
            "cost_violation": None,
            "soft_limit_exceeded": False,
            "steps_started": 0,
            "started_at": None,
            "elapsed_seconds": 0.0,
            "paused_seconds": 0.0,
            "waiting_since": None,
            "wait_credits": {},
            "wait_credits_schema": 1,
            "active_wait": None,
            "cost_usd": 0.0,
        },
        "provenance": _clean_dict(provenance),
        "created_at": _utc_now_iso(),
        "updated_at": _utc_now_iso(),
        "completed_at": None,
        "last_transition": None,
    }
    validate_assignment(assignment)
    return assignment


def validate_assignment(assignment: Dict[str, Any]) -> None:
    if not isinstance(assignment, dict):
        raise TaskLifecycleError("assignment must be a dict")
    if assignment.get("schema_version") != ASSIGNMENT_SCHEMA_VERSION:
        raise TaskLifecycleError("assignment schema_version mismatch")
    if not str(assignment.get("assignment_id") or "").strip():
        raise TaskLifecycleError("assignment_id is required")
    if not str(assignment.get("objective") or "").strip():
        raise TaskLifecycleError("assignment objective is required")
    if assignment.get("status") not in ASSIGNMENT_STATES:
        raise TaskLifecycleError(
            f"unknown assignment status '{assignment.get('status')}'")
    steps = assignment.get("steps")
    if not isinstance(steps, list):
        raise TaskLifecycleError("assignment steps must be a list")
    ids: List[str] = []
    for step in steps:
        if not isinstance(step, dict):
            raise TaskLifecycleError("each assignment step must be a dict")
        step_id = str(step.get("step_id") or "").strip()
        if not step_id or step_id in ids:
            raise TaskLifecycleError(
                f"assignment step id '{step_id}' is missing or duplicated")
        ids.append(step_id)
        if step.get("operation_type") not in OPERATION_TYPES:
            raise TaskLifecycleError(
                f"step {step_id} has an unsupported operation type")
        if not _ADAPTER_RE.match(str(step.get("adapter") or "")):
            raise TaskLifecycleError(
                f"step {step_id} has an invalid adapter name")
        if step.get("status") not in STEP_STATUSES:
            raise TaskLifecycleError(
                f"step {step_id} has an unknown status")
        try:
            normalize_requirements(step.get("requires") or [])
        except ValueError as exc:
            raise TaskLifecycleError(
                f"step {step_id} has invalid requirements: {exc}") from exc
    try:
        normalize_facts(assignment.get("facts") or [])
    except ValueError as exc:
        raise TaskLifecycleError(
            f"assignment has invalid facts: {exc}") from exc
    try:
        requirements = normalize_business_requirements(
            assignment.get("business_requirements") or [])
    except ValueError as exc:
        raise TaskLifecycleError(
            f"assignment has invalid business requirements: {exc}") from exc
    requirement_ids = {
        str(item.get("requirement_id")) for item in requirements
    }
    for criterion in assignment.get("completion_criteria") or []:
        if not isinstance(criterion, dict):
            continue
        if str(criterion.get("kind") or "") != "business_result":
            continue
        requirement_id = str(criterion.get("requirement_id") or "")
        if requirement_id not in requirement_ids:
            raise TaskLifecycleError(
                "a business_result criterion must name a durable business "
                "requirement")
        if criterion.get("required", True) is not True:
            raise TaskLifecycleError(
                "a business_result criterion must be required")
    known = set(ids)
    for step in steps:
        for dependency in step.get("depends_on") or []:
            if dependency not in known:
                raise TaskLifecycleError(
                    f"step {step['step_id']} depends on unknown "
                    f"step {dependency}")
    grant = assignment.get("standing_authority")
    if grant is not None:
        if not isinstance(grant, dict) or not str(
                grant.get("grant_id") or "").strip():
            raise TaskLifecycleError(
                "standing_authority must carry a grant_id")
        if set(grant.get("actions") or []) - {"outbound"}:
            raise TaskLifecycleError(
                "standing_authority carries an unsupported action")
        maximum = int(grant.get("max_effects") or 0)
        used = int(grant.get("used_effects") or 0)
        if maximum < 1 or used < 0 or used > maximum:
            raise TaskLifecycleError(
                "standing_authority use is outside its bound")
        if grant.get("actions") and not (grant.get("recipients") or []):
            raise TaskLifecycleError(
                "outbound standing_authority must name recipients")
    _assert_acyclic(steps)


def _assert_acyclic(steps: Sequence[Dict[str, Any]]) -> None:
    graph = {
        step["step_id"]: list(step.get("depends_on") or [])
        for step in steps
    }
    visiting: set = set()
    visited: set = set()

    def visit(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            raise TaskLifecycleError(
                f"assignment dependency cycle at step {node}")
        visiting.add(node)
        for dependency in graph.get(node, []):
            visit(dependency)
        visiting.remove(node)
        visited.add(node)

    for step_id in graph:
        visit(step_id)


def step_by_id(assignment: Dict[str, Any], step_id: str) -> Optional[Dict[str, Any]]:
    for step in assignment.get("steps") or []:
        if step.get("step_id") == step_id:
            return step
    return None


def _dependency_done(step: Dict[str, Any], by_id: Dict[str, Dict[str, Any]]) -> bool:
    for dependency in step.get("depends_on") or []:
        target = by_id.get(dependency)
        if target is None:
            return False
        if target.get("status") not in ("applied", "skipped"):
            return False
    return True


def ready_steps(
    assignment: Dict[str, Any],
    *,
    task_authorization: str = "read_only",
) -> List[Dict[str, Any]]:
    """Pending steps whose dependency graph AND business readiness hold."""
    by_id = {step["step_id"]: step for step in assignment.get("steps") or []}
    ready = []
    for step in assignment.get("steps") or []:
        if step.get("status") != "pending" or not _dependency_done(step, by_id):
            continue
        decision = evaluate_step_readiness(
            step, assignment, task_authorization=task_authorization)
        if decision["eligible"]:
            ready.append(step)
    return ready


def downstream_step_ids(
    assignment: Dict[str, Any], step_ids: Iterable[str],
) -> List[str]:
    """The named steps plus every step transitively depending on them."""
    selected = {str(item) for item in step_ids}
    changed = True
    while changed:
        changed = False
        for step in assignment.get("steps") or []:
            if step.get("step_id") in selected:
                continue
            if selected & set(step.get("depends_on") or []):
                selected.add(step["step_id"])
                changed = True
    order = [step["step_id"] for step in assignment.get("steps") or []
             if step.get("step_id") in selected]
    return order


def derive_state(
    assignment: Dict[str, Any],
    *,
    task_authorization: str = "",
) -> str:
    """Derive the assignment state from plan and task facts.

    ``completed`` is deliberately strict: every REQUIRED step must have
    applied (or been explicitly skipped) and every required deliverable must
    exist. Partial progress never becomes completed.
    """
    if task_authorization == "cancelled" or assignment.get("status") == "cancelled":
        return "cancelled"
    steps = assignment.get("steps") or []
    required = [step for step in steps if step.get("required", True)]
    if any(step.get("status") == "awaiting_approval" for step in steps):
        return "waiting"
    if any(step.get("status") == "waiting" for step in steps):
        return "waiting"
    if any(step.get("status") == "uncertain" for step in steps):
        return "blocked"
    if any(step.get("status") == "failed" for step in required):
        return "partial" if any(
            step.get("status") == "applied" for step in required) else "failed"
    if any(step.get("status") in ("running",) for step in steps):
        return "running"
    if ready_steps(assignment, task_authorization=task_authorization):
        return "running"
    if all(step.get("status") in ("applied", "skipped") for step in required):
        deliverables = assignment.get("deliverables") or []
        if any(
            item.get("required", True)
            and item.get("status") != "applied"
            for item in deliverables
        ):
            return "partial"
        return "completed"
    if any(step.get("status") in ("applied", "skipped") for step in required):
        return "partial"
    return "blocked"


def _projected_aggregate_proof(step: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    def label(value: Any, private: bool = False) -> bool:
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            return False
        if not value.isprintable() or any(c in value for c in "/\\~"):
            return False
        if value in (".", "..") or value.startswith(("./", "../")):
            return False
        if len(value) > 1 and value[1] == ":" and value[0].isalpha():
            return False
        return not (private and value.startswith("_"))

    def identity(obj: Any) -> Optional[tuple]:
        if not isinstance(obj, dict):
            return None
        resource_id = obj.get("resource_id")
        sheet = obj.get("sheet")
        version = obj.get("source_version")
        if (
            all(isinstance(x, str) and x for x in (resource_id, sheet, version))
            and label(sheet)
            and label(version)
        ):
            return resource_id, sheet, version
        return None

    def count(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    if not isinstance(step, dict):
        return None
    if step.get("adapter") != "dataset.aggregate" or step.get("status") != "applied":
        return None
    inputs, result = step.get("inputs"), step.get("result")
    if not isinstance(inputs, dict) or not isinstance(result, dict):
        return None
    operation = inputs.get("operation")
    if operation not in ("sum", "count") or result.get("operation") != operation:
        return None
    single, many = inputs.get("resource_binding"), inputs.get("resource_bindings")
    if single is not None and many is not None:
        return None
    if single is not None:
        bindings, is_single = [single], True
    elif isinstance(many, list):
        bindings, is_single = many, False
    else:
        return None
    if not 1 <= len(bindings) <= 100:
        return None
    identities, seen, seen_sources = [], set(), set()
    for binding in bindings:
        ident = identity(binding)
        if ident is None or ident in seen or (ident[1], ident[2]) in seen_sources:
            return None
        seen.add(ident)
        seen_sources.add((ident[1], ident[2]))
        identities.append(ident)
    evidence, total = result.get("evidence"), result.get("selected_count")
    if (
        not isinstance(evidence, list)
        or len(evidence) != len(identities)
        or not count(total)
    ):
        return None
    result_version = result.get("source_version")
    if is_single:
        if not isinstance(result_version, str) or result_version != identities[0][2]:
            return None
    elif result_version is not None:
        if not isinstance(result_version, str) or (
            result_version and any(result_version != i[2] for i in identities)
        ):
            return None
    sources, evidence_total = [], 0
    for item, (resource_id, sheet, version) in zip(evidence, identities):
        if (
            not isinstance(item, dict)
            or item.get("kind") != "connected_aggregate"
            or item.get("operation") != operation
        ):
            return None
        if identity(item) != (resource_id, sheet, version):
            return None
        item_count = item.get("selected_count")
        if not count(item_count):
            return None
        evidence_total += item_count
        sources.append(
            {"sheet": sheet, "version": version, "selected_count": item_count}
        )
    if evidence_total != total:
        return None
    proof: Dict[str, Any] = {"operation": operation, "sources": sources}
    measurement, unit = inputs.get("measurement_unit"), inputs.get("unit_column")
    if (
        isinstance(measurement, str)
        and measurement
        and measurement == result.get("unit")
        and label(unit, True)
    ):
        proof["unit_column"] = unit
    return proof


def _projected_row_scope(step: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Bounded row scope for one applied aggregate step.

    The executor reads ``step.inputs.filters`` exclusively and compares the
    literal ``operator`` key against ``"eq"``. Project only that exact shape:
    no aliases and no result-side fallback. Only the equality column name and
    the selected row count leave this projection; the filter value, aggregate
    value, raw records and the filter object itself stay out of the read model.
    """
    if step.get("adapter") != "dataset.aggregate":
        return None
    if step.get("status") != "applied":
        return None
    result = step.get("result")
    if not isinstance(result, dict):
        return None
    selected_count = result.get("selected_count")
    if (isinstance(selected_count, bool)
            or not isinstance(selected_count, int)
            or selected_count < 0):
        return None
    inputs = step.get("inputs")
    if not isinstance(inputs, dict):
        return None
    filters = inputs.get("filters")
    if not isinstance(filters, list) or len(filters) != 1:
        return None
    raw_filter = filters[0]
    if not isinstance(raw_filter, dict):
        return None
    if raw_filter.get("operator") != "eq":
        return None
    if "value" not in raw_filter:
        return None
    raw_column = raw_filter.get("column")
    if not isinstance(raw_column, str):
        return None
    column = _bounded(raw_column.strip(), 200)
    if not column or column.startswith("_"):
        return None
    return {"column": column, "selected_count": selected_count}


_PRICE_PROOF_MAX_LINES = 500
_PRICE_PROOF_LABEL_LIMIT = 200
_DISCOUNT_DATES_MAX_RULES = 20


def _canonical_calendar_day(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return None
    return value


def _projected_discount_dates(step: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if step.get("status") != "applied":
        return None
    if step.get("adapter") != "quote.calculate":
        return None
    result = step.get("result")
    if not isinstance(result, dict):
        return None
    receipt = result.get("calculation_receipt")
    if not isinstance(receipt, dict):
        return None
    as_of = _canonical_calendar_day(receipt.get("discount_as_of"))
    if as_of is None:
        return None
    discount_rules = receipt.get("discount_rules")
    if not isinstance(discount_rules, list) or len(discount_rules) > _DISCOUNT_DATES_MAX_RULES:
        return None
    windows: List[Dict[str, str]] = []
    seen: set = set()
    for rule in discount_rules:
        if not isinstance(rule, dict):
            return None
        raw_from = rule.get("effective_from")
        raw_to = rule.get("effective_to")
        if raw_from is None and raw_to is None:
            continue
        effective_from = _canonical_calendar_day(raw_from) if raw_from is not None else None
        effective_to = _canonical_calendar_day(raw_to) if raw_to is not None else None
        if (
            (raw_from is not None and effective_from is None)
            or (raw_to is not None and effective_to is None)
        ):
            return None
        if (
            effective_from is not None
            and effective_to is not None
            and effective_from > effective_to
        ):
            return None
        key = (effective_from, effective_to)
        if key in seen:
            continue
        seen.add(key)
        window: Dict[str, str] = {}
        if effective_from is not None:
            window["effective_from"] = effective_from
        if effective_to is not None:
            window["effective_to"] = effective_to
        windows.append(window)
    if not windows:
        return None
    return {"as_of": as_of, "windows": windows}


def _price_proof_text(value: Any) -> Optional[str]:
    """A required, nonblank string without rewriting it."""
    if not isinstance(value, str) or not value.strip():
        return None
    return value

def _exact_currency_code(value: Any) -> bool:
    """An explicitly confirmed three-letter uppercase ASCII currency code."""
    return (
        isinstance(value, str)
        and len(value) == 3
        and all("A" <= character <= "Z" for character in value)
    )


def _projected_price_proof(step: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Bounded price provenance for one applied quote calculation.

    The projection is driven only by ``result.calculation_receipt
    .line_evidence`` and the two explicit input bindings. Each evidence
    source ref must agree with the server binding and the price column, and
    its row must be a positive integer. A present ``sheet_row`` must agree
    with ``row``, rows must be distinct, and a present ``inputs.line_items``
    must have exactly the same length as the evidence. Dated evidence carries
    one canonical evaluation day plus at least one inclusive validity bound
    on every row; all rows must share that evaluation day. Partial, malformed
    or inconsistent date evidence omits the whole proof, while undated legacy
    rows keep the original proof shape. Any inconsistency, including empty
    evidence, omits the whole proof; raw items, prices, filters, date payloads
    and evidence payloads never leave the calculation receipt.
    """
    if step.get("adapter") != "quote.calculate":
        return None
    if step.get("status") != "applied":
        return None
    result = step.get("result")
    if not isinstance(result, dict):
        return None
    receipt = result.get("calculation_receipt")
    if not isinstance(receipt, dict):
        return None
    line_evidence = receipt.get("line_evidence")
    if (not isinstance(line_evidence, list)
            or not line_evidence
            or len(line_evidence) > _PRICE_PROOF_MAX_LINES):
        return None
    inputs = step.get("inputs")
    if not isinstance(inputs, dict):
        return None
    if "line_items" in inputs:
        line_items = inputs.get("line_items")
        if not isinstance(line_items, list):
            return None
        if len(line_items) != len(line_evidence):
            return None
    lookup = inputs.get("price_lookup")
    binding = inputs.get("source_binding")
    if not isinstance(lookup, dict) or not isinstance(binding, dict):
        return None
    confirmed_mode = "confirmed_price_currency" in lookup
    if confirmed_mode and "currency_column" in lookup:
        return None
    item_column = _price_proof_text(lookup.get("item_column"))
    price_column = _price_proof_text(lookup.get("price_column"))
    confirmed_currency = (
        lookup.get("confirmed_price_currency") if confirmed_mode else None)
    currency_column = (
        None if confirmed_mode
        else _price_proof_text(lookup.get("currency_column")))
    if confirmed_mode and not _exact_currency_code(confirmed_currency):
        return None
    lookup_resource = _price_proof_text(lookup.get("resource_id"))
    lookup_version = _price_proof_text(lookup.get("source_version"))
    binding_sheet = _price_proof_text(binding.get("sheet"))
    binding_version = _price_proof_text(binding.get("source_version"))
    binding_resource = _price_proof_text(binding.get("resource_id"))
    if (
        item_column is None
        or price_column is None
        or (not confirmed_mode and currency_column is None)
        or lookup_resource is None
        or lookup_version is None
        or binding_sheet is None
        or binding_version is None
        or binding_resource is None
    ):
        return None
    if lookup_resource != binding_resource or lookup_version != binding_version:
        return None
    if (confirmed_mode
            and _price_proof_text(receipt.get("currency")) != confirmed_currency):
        return None
    sheet = _bounded(binding_sheet.strip(), _PRICE_PROOF_LABEL_LIMIT)
    column = _bounded(price_column.strip(), _PRICE_PROOF_LABEL_LIMIT)
    if not sheet or not column:
        return None
    date_keys = ("evaluated_date", "valid_from", "valid_to")
    rows: List[int] = []
    seen_rows: set = set()
    row_dates: List[Dict[str, Any]] = []
    evaluated_dates: set = set()
    undated_rows = 0
    for entry in line_evidence:
        if not isinstance(entry, dict):
            return None
        source_ref = entry.get("source_ref")
        if not isinstance(source_ref, dict):
            return None
        if _price_proof_text(source_ref.get("resource_id")) != binding_resource:
            return None
        if _price_proof_text(source_ref.get("version")) != binding_version:
            return None
        if _price_proof_text(source_ref.get("sheet")) != binding_sheet:
            return None
        if confirmed_mode and "currency_column" in source_ref:
            return None
        if _price_proof_text(source_ref.get("price_column")) != price_column:
            return None
        if (confirmed_mode
                and _price_proof_text(
                    source_ref.get("confirmed_price_currency"))
                != confirmed_currency):
            return None
        row = source_ref.get("row")
        if isinstance(row, bool) or not isinstance(row, int) or row < 1:
            return None
        if "sheet_row" in source_ref:
            sheet_row = source_ref.get("sheet_row")
            if (isinstance(sheet_row, bool)
                    or not isinstance(sheet_row, int)
                    or sheet_row != row):
                return None
        if row in seen_rows:
            return None
        seen_rows.add(row)
        rows.append(row)
        present_date_keys = [key for key in date_keys if key in source_ref]
        if not present_date_keys:
            undated_rows += 1
            continue
        evaluated_date = _canonical_calendar_day(
            source_ref.get("evaluated_date"))
        if evaluated_date is None:
            return None
        row_date: Dict[str, Any] = {"row": row}
        has_bound = False
        if "valid_from" in source_ref:
            valid_from = _canonical_calendar_day(source_ref.get("valid_from"))
            if valid_from is None or evaluated_date < valid_from:
                return None
            row_date["valid_from"] = valid_from
            has_bound = True
        if "valid_to" in source_ref:
            valid_to = _canonical_calendar_day(source_ref.get("valid_to"))
            if valid_to is None or evaluated_date > valid_to:
                return None
            row_date["valid_to"] = valid_to
            has_bound = True
        if not has_bound:
            return None
        evaluated_dates.add(evaluated_date)
        row_dates.append(row_date)
    if row_dates and undated_rows:
        return None
    if row_dates and len(evaluated_dates) != 1:
        return None
    proof = {
        "sheet": sheet,
        "version": binding_version,
        "column": column,
        "rows": rows,
    }
    if confirmed_mode:
        proof["confirmed_price_currency"] = confirmed_currency
    if row_dates:
        proof["evaluated_date"] = next(iter(evaluated_dates))
        proof["row_dates"] = row_dates
    return proof


def _review_breakdown(fields, value):
    from decimal import Decimal, InvalidOperation

    pattern = re.compile(r"\A[0-9]{1,16}(?:\.[0-9]{1,2}0{0,18})?\Z")

    def is_plain_amount(amount):
        return isinstance(amount, str) and pattern.fullmatch(amount) is not None

    if not isinstance(fields, dict):
        return None

    item_subtotal = fields.get("item_subtotal")
    freight = fields.get("freight")
    tax_amount = fields.get("tax_amount")
    tax_treatment = fields.get("tax_treatment")
    tax_included = fields.get("tax_included")
    is_inclusive_tax = fields.get("is_inclusive_tax")

    if not all(is_plain_amount(amount) for amount in (item_subtotal, freight, tax_amount, value)):
        return None

    if tax_treatment == "added":
        if tax_included is not False or is_inclusive_tax is not False:
            return None
        charged_tax = tax_amount
    elif tax_treatment == "included":
        if tax_included is not True or is_inclusive_tax is not True:
            return None
        charged_tax = "0"
    else:
        return None

    try:
        subtotal_value = Decimal(item_subtotal)
        freight_value = Decimal(freight)
        tax_value = Decimal(tax_amount)
        total_value = Decimal(value)
        charged_tax_value = Decimal(charged_tax)
    except InvalidOperation:
        return None

    if subtotal_value + freight_value + charged_tax_value != total_value:
        return None

    if tax_treatment == "included" and tax_value > total_value:
        return None

    return {
        "item_subtotal": f"{subtotal_value:.2f}",
        "freight": f"{freight_value:.2f}",
        "tax_amount": f"{tax_value:.2f}",
        "tax_treatment": tax_treatment,
    }


def _projected_read_review(step):
    if not isinstance(step, dict):
        return None
    if (
        step.get("status") != "applied"
        or step.get("effect") != "read_only"
        or step.get("adapter") != "action.registry"
    ):
        return None
    result = step.get("result")
    payload = result.get("data") if isinstance(result, dict) else None
    if not isinstance(payload, dict) or payload.get("status") != "success":
        return None
    review, receipt = payload.get("review_result"), payload.get("read_receipt")
    if (
        not isinstance(review, dict)
        or not isinstance(receipt, dict)
        or receipt.get("access") != "granted"
    ):
        return None
    fields = receipt.get("fields")
    if (
        not isinstance(fields, dict)
        or fields.get("sources") != review.get("sources")
        or fields.get("total") != review.get("value")
        or fields.get("currency") != review.get("unit")
    ):
        return None
    resource_id = receipt.get("resource_id")
    if not isinstance(resource_id, str) or not resource_id or len(resource_id) > 128:
        return None
    value = review.get("value")
    if isinstance(value, bool):
        return None
    value = str(value) if isinstance(value, (int, float)) else value
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 64
        or re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value) is None
    ):
        return None
    unit = review.get("unit")
    if not isinstance(unit, str) or re.fullmatch(r"[A-Z]{3}", unit) is None:
        return None
    sources = review.get("sources")
    if not isinstance(sources, list) or not 1 <= len(sources) <= 35:
        return None
    projected, matched = [], False
    for source in sources:
        if not isinstance(source, dict) or set(source) != {
            "kind",
            "resource_id",
            "version",
        }:
            return None
        kind, sid, version = source["kind"], source["resource_id"], source["version"]
        if (
            not isinstance(kind, str)
            or not kind
            or len(kind) > 80
            or not isinstance(sid, str)
            or not sid
            or len(sid) > 128
            or not isinstance(version, str)
            or len(version) > 128
        ):
            return None
        matched = matched or sid == resource_id
        projected.append({"kind": kind, "resource_id": sid, "version": version})
    if not matched:
        return None
    result = {"result_value": value, "result_unit": unit, "result_sources": projected}
    if "item_subtotal" in fields:
        result_breakdown = _review_breakdown(fields, value)
        if result_breakdown is None:
            return None
        result["result_breakdown"] = result_breakdown
    return result


_FORMULA_PROOF_MAX_DEPENDENCIES = 20
_FORMULA_PROOF_DEPENDENCY_FIELDS = (
    "sheet", "cell", "role", "value", "formula", "source",
)
_PRICE_PROOF_ANCHOR_ROW = 1
_PRICE_PROOF_MAX_ELIGIBLE = 32
_PRICE_PROOF_A1 = re.compile(r"^([A-Z]{1,3})([1-9][0-9]{0,6})$")
_PRICE_PROOF_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _formula_unquote_sheet(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] == "'":
        text = text[1:-1].replace("''", "'")
    return text.strip()


def _formula_sheet_key(value: Any) -> str:
    return " ".join(_formula_unquote_sheet(value).casefold().split())


def _formula_proof_coordinate(
    value: Any, fallback_sheet: Any = None,
) -> Optional[Dict[str, Any]]:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    sheet = _formula_unquote_sheet(fallback_sheet)
    if "!" in text:
        sheet_text, text = text.rsplit("!", 1)
        sheet = _formula_unquote_sheet(sheet_text)
    local = text.strip().replace("$", "").upper()
    match = _PRICE_PROOF_A1.fullmatch(local)
    if match is None or not sheet:
        return None
    return {
        "sheet": sheet,
        "sheet_key": _formula_sheet_key(sheet),
        "cell": local,
        "column": match.group(1),
        "row": int(match.group(2)),
    }


def _normalized_price_formula_fingerprint(
    formula: Any, cell: Any,
) -> Optional[str]:
    """Hash one formula translated to its column's row-1 anchor."""
    if not isinstance(formula, str) or not formula.strip():
        return None
    if not isinstance(cell, str):
        return None
    local = cell.strip().replace("$", "").upper()
    match = _PRICE_PROOF_A1.fullmatch(local)
    if match is None:
        return None
    anchor = f"{match.group(1)}{_PRICE_PROOF_ANCHOR_ROW}"
    try:
        from openpyxl.formula.translate import Translator
        translated = Translator(
            formula, origin=local).translate_formula(anchor)
    except Exception:  # noqa: BLE001 — malformed formula is not evidence
        return None
    return canonical_sha256({
        "anchor_row": _PRICE_PROOF_ANCHOR_ROW,
        "translated_formula": translated,
    })


def _eligible_price_proof_identities(
    formula_proof: Any,
) -> Dict[str, Dict[str, Any]]:
    """Raw applied proof -> eligible local A1 price cells with identities.

    Only computed same-row dependents of the selected formula qualify. The
    selected cell itself, unresolved/independent cells, uncomputed cells,
    manual markers, other sheets/rows and malformed or conflicting duplicate
    entries are excluded. No formula expression is returned; the fingerprint
    is the stored normalized row-1-anchored SHA-256 from the exact private
    ``_same_row_formula_fingerprints`` map.
    """
    if not isinstance(formula_proof, Mapping):
        return {}
    if formula_proof.get("manual") is True:
        return {}
    selected = _formula_proof_coordinate(formula_proof.get("cell"))
    if selected is None:
        return {}
    version = _price_proof_text(formula_proof.get("workbook_revision"))
    if version is None:
        return {}
    entries = formula_proof.get("same_row_formula_dependents")
    if not isinstance(entries, list):
        return {}
    fingerprints = formula_proof.get("_same_row_formula_fingerprints")
    if not isinstance(fingerprints, dict):
        return {}
    candidates: Dict[str, List[Dict[str, Any]]] = {}
    for raw in entries[:_PRICE_PROOF_MAX_ELIGIBLE * 4]:
        if not isinstance(raw, Mapping):
            continue
        if str(raw.get("status") or "").strip().lower() != "dependent":
            continue
        if raw.get("manual") is True or raw.get("computed") is False:
            continue
        fallback = raw.get("sheet")
        if fallback in (None, ""):
            fallback = selected["sheet"]
        coordinate = _formula_proof_coordinate(raw.get("cell"), fallback)
        if coordinate is None:
            continue
        if coordinate["sheet_key"] != selected["sheet_key"]:
            continue
        if coordinate["row"] != selected["row"]:
            continue
        if coordinate["cell"] == selected["cell"]:
            continue
        fingerprint = fingerprints.get(coordinate["cell"])
        if (not isinstance(fingerprint, str)
                or _PRICE_PROOF_SHA256.fullmatch(fingerprint) is None):
            continue
        identity = {
            "sheet": selected["sheet"],
            "column": coordinate["column"],
            "workbook_revision": version,
            "formula_fingerprint": fingerprint,
            "anchor_row": _PRICE_PROOF_ANCHOR_ROW,
        }
        candidates.setdefault(coordinate["cell"], []).append(identity)
    eligible: Dict[str, Dict[str, Any]] = {}
    for cell in sorted(
            candidates,
            key=lambda value: (
                len(candidates[value][0]["column"]),
                candidates[value][0]["column"],
                int(_PRICE_PROOF_A1.fullmatch(value).group(2)),
            )):
        if len(eligible) >= _PRICE_PROOF_MAX_ELIGIBLE:
            break
        distinct: Dict[str, Dict[str, Any]] = {}
        for identity in candidates[cell]:
            distinct[canonical_sha256(identity)] = identity
        if len(distinct) != 1:
            # Conflicting duplicate evidence is ambiguous, never eligible.
            continue
        eligible[cell] = next(iter(distinct.values()))
    return eligible


def _projected_formula_proof(step: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Bounded formula provenance for one applied workbook or dataset read.

    Only the evaluated cell's identity, formula, computed amount, workbook
    revision, cached value and at most twenty dependency descriptors leave the
    adapter result. Arbitrary result keys and dependency keys are never copied.
    A proof missing any required identity field or the computed amount is
    omitted in full.
    """
    if step.get("adapter") not in ("workbook.read", "dataset.read"):
        return None
    if step.get("status") != "applied":
        return None
    result = step.get("result")
    if not isinstance(result, dict):
        return None
    raw = result.get("formula_proof")
    if not isinstance(raw, dict):
        return None
    cell = _price_proof_text(raw.get("cell"))
    formula = _price_proof_text(raw.get("formula"))
    computation = _price_proof_text(raw.get("computation"))
    workbook_revision = _price_proof_text(raw.get("workbook_revision"))
    if (
        cell is None
        or formula is None
        or computation is None
        or re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?", computation) is None
        or workbook_revision is None
    ):
        return None
    dependencies = raw.get("dependencies")
    if not isinstance(dependencies, list):
        return None
    projected_dependencies = []
    for dependency in dependencies[:_FORMULA_PROOF_MAX_DEPENDENCIES]:
        if not isinstance(dependency, dict):
            continue
        projected_dependencies.append({
            field: _bounded(
                _price_proof_text(dependency.get(field)), _PRICE_PROOF_LABEL_LIMIT)
            for field in _FORMULA_PROOF_DEPENDENCY_FIELDS
        })
    proof = {
        "cell": _bounded(cell, _PRICE_PROOF_LABEL_LIMIT),
        "formula": _bounded(formula, _PRICE_PROOF_LABEL_LIMIT),
        "computation": _bounded(computation, _PRICE_PROOF_LABEL_LIMIT),
        "workbook_revision": _bounded(
            workbook_revision, _PRICE_PROOF_LABEL_LIMIT),
        "cached_value": _bounded(
            _price_proof_text(raw.get("cached_value")), _PRICE_PROOF_LABEL_LIMIT),
        "dependencies": projected_dependencies,
    }
    provenance = raw.get("provenance")
    if (
        isinstance(provenance, dict)
        and provenance.get("kind") == "formula_candidate_selection"
    ):
        question_id = _price_proof_text(provenance.get("question_id"))
        step_id = _price_proof_text(step.get("step_id"))
        source_step_id = _price_proof_text(provenance.get("source_step_id"))
        source_version = _price_proof_text(provenance.get("source_version"))
        if (
            question_id is not None
            and step_id is not None
            and source_step_id == step_id
            and source_version == workbook_revision
        ):
            proof["selected_for_question_id"] = _bounded(
                question_id, _PRICE_PROOF_LABEL_LIMIT)
    proof["eligible_price_cells"] = list(
        _eligible_price_proof_identities(raw))
    return proof


def _projected_reviewed_freight(
    step: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Selected scalar provenance for one applied, revalidated freight quote."""
    if step.get("adapter") != "quote.calculate" or step.get("status") != "applied":
        return None
    result = step.get("result")
    receipt = result.get("freight_guidance_receipt") if isinstance(
        result, dict) else None
    if not isinstance(receipt, dict):
        return None
    if "manual" in receipt and receipt.get("manual") is not False:
        return None
    fields = (
        "lesson_id", "lesson_revision", "source_step_id", "resource_id",
        "workbook_revision", "amount", "currency")
    projected = {}
    for field in fields:
        value = receipt.get(field)
        if _price_proof_text(value) is None:
            return None
        projected[field] = _bounded(value, _PRICE_PROOF_LABEL_LIMIT)
    if receipt.get("freight_status") == "estimate":
        projected["freight_status"] = "estimate"
    if receipt.get("decision") in ("included", "separate"):
        projected["decision"] = receipt["decision"]
    for field in (
        "actor", "question_id", "price_cell", "freight_cell",
        "original_amount", "amount_added", "price_treatment",
        "price_treatment_source", "decision_source", "lesson_price_cell",
        "price_formula_fingerprint",
    ):
        value = receipt.get(field)
        if _price_proof_text(value) is None:
            continue
        projected[field] = _bounded(value, _PRICE_PROOF_LABEL_LIMIT)
    price_proof = receipt.get("price_proof")
    if isinstance(price_proof, Mapping):
        bounded_proof: Dict[str, Any] = {}
        for field in (
            "resource_id", "workbook_revision", "source_version", "sheet",
            "column", "cell", "formula_fingerprint", "status",
        ):
            value = price_proof.get(field)
            if field == "resource_id" and type(value) is int:
                bounded_proof[field] = value
            elif _price_proof_text(value) is not None:
                bounded_proof[field] = _bounded(
                    value, _PRICE_PROOF_LABEL_LIMIT)
        anchor_row = price_proof.get("anchor_row")
        if type(anchor_row) is int and anchor_row >= 1:
            bounded_proof["anchor_row"] = anchor_row
        if bounded_proof:
            projected["price_proof"] = bounded_proof
    eligible_cells = receipt.get("eligible_price_cells")
    if isinstance(eligible_cells, list):
        projected["eligible_price_cells"] = [
            _bounded(cell, 16) for cell in eligible_cells[:32]
            if isinstance(cell, str) and cell
        ]
    return projected


_MANUAL_FREIGHT_RECEIPT_FIELDS = (
    "amount", "currency", "source_step_id", "resource_id",
    "workbook_revision", "actor", "question_id", "price_cell",
    "freight_cell", "original_amount", "amount_added", "decision",
)


def _projected_manual_freight(
    step: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Selected scalar provenance for one applied manual freight quote.

    Manual receipts are never lesson-backed. Every contracted field is
    required, lesson-linked receipts are ambiguous and skipped, and the
    explicit ``manual`` marker keeps them out of reviewed freight. An empty
    ``lesson_id`` or ``lesson_revision`` on an actual calculator receipt is
    tolerated but never projected; any populated or other lesson key skips
    the receipt.
    """
    if not isinstance(step, dict):
        return None
    if step.get("adapter") != "quote.calculate" or step.get("status") != "applied":
        return None
    result = step.get("result")
    receipt = result.get("freight_guidance_receipt") if isinstance(
        result, dict) else None
    if not isinstance(receipt, dict) or receipt.get("manual") is not True:
        return None
    for key, value in receipt.items():
        if not (isinstance(key, str) and key.startswith("lesson_")):
            continue
        if key not in ("lesson_id", "lesson_revision"):
            return None
        if not (isinstance(value, str) and value == ""):
            return None
    if receipt.get("decision") not in ("included", "separate"):
        return None
    projected: Dict[str, Any] = {"manual": True}
    for field in _MANUAL_FREIGHT_RECEIPT_FIELDS:
        value = receipt.get(field)
        if _price_proof_text(value) is None:
            return None
        projected[field] = _bounded(value, _PRICE_PROOF_LABEL_LIMIT)
    return projected


_REVIEWED_QUANTITY_RECEIPT_FIELDS = (
    "lesson_id", "lesson_revision", "source_step_id", "resource_id",
    "workbook_revision", "quantity", "unit", "proof_sha256",
)


def _projected_reviewed_quantity(
    step: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Selected scalar receipt for one saved reviewed-quantity calculation."""
    if step.get("adapter") != "formula.calculate":
        return None
    if step.get("status") != "applied":
        return None
    result = step.get("result")
    receipt = (
        result.get("reviewed_quantity_receipt")
        if isinstance(result, dict) else None)
    if not isinstance(receipt, dict):
        return None
    projected = {}
    for field in _REVIEWED_QUANTITY_RECEIPT_FIELDS:
        value = receipt.get(field)
        if _price_proof_text(value) is None:
            return None
        projected[field] = _bounded(value, _PRICE_PROOF_LABEL_LIMIT)
    return projected


def _projected_reviewed_service_price(
    step: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Selected scalar evidence for one applied mentor-reviewed service rate."""
    if step.get("operation_type") != "calculate":
        return None
    if step.get("adapter") != "quote.calculate":
        return None
    if step.get("status") != "applied":
        return None
    inputs = step.get("inputs")
    if not isinstance(inputs, dict):
        return None
    receipt = inputs.get("reviewed_service_price_receipt")
    if not isinstance(receipt, dict):
        return None
    terms = receipt.get("commercial_terms")
    binding = receipt.get("email_source_binding")
    revision = receipt.get("revision")
    if (not isinstance(terms, dict) or not isinstance(binding, dict)
            or type(revision) is not int or revision < 1):
        return None
    price = terms.get("service_unit_price")
    if not isinstance(price, dict):
        return None
    value = price.get("value")
    currency = price.get("currency")
    unit = price.get("unit")
    if _price_proof_text(value) is None:
        return None
    if not _exact_currency_code(currency):
        return None
    if _price_proof_text(unit) is None:
        return None
    projected: Dict[str, Any] = {
        "value": _bounded(value, _PRICE_PROOF_LABEL_LIMIT),
        "currency": currency,
        "unit": _bounded(unit, _PRICE_PROOF_LABEL_LIMIT),
        "lesson_revision": str(revision),
    }
    for field, raw in (
        ("lesson_id", receipt.get("lesson_id")),
        ("digest", receipt.get("digest")),
        ("source_revision", binding.get("source_revision")),
    ):
        if _price_proof_text(raw) is None:
            return None
        projected[field] = _bounded(raw, _PRICE_PROOF_LABEL_LIMIT)
    return projected


_QUOTE_REVIEW_MAX_LINES = 40
_QUOTE_REVIEW_LINE_LIMIT = 500


def _projected_quote_review_lines(
    step: Dict[str, Any],
) -> Optional[List[str]]:
    """Verified quote summary lines for one current applied calculation.

    Any malformed, overlong, or excess nonblank summary line rejects the
    entire disclosure; only blank string separators are skipped.
    """
    if step.get("operation_type") != "calculate":
        return None
    if step.get("adapter") != "quote.calculate":
        return None
    if step.get("status") != "applied":
        return None
    result = step.get("result")
    if not isinstance(result, dict) or result.get("measure") != "quote_total":
        return None
    if result.get("operation") != "line_items":
        return None
    if _price_proof_text(result.get("value")) is None:
        return None
    unit = result.get("unit")
    if not _exact_currency_code(unit):
        return None
    receipt = result.get("calculation_receipt")
    if not isinstance(receipt, dict):
        return None
    if unit != receipt.get("currency"):
        return None
    if "currency" in result and result.get("currency") != unit:
        return None
    if any(field in receipt for field in (
            "gross_margin", "selling_subtotal", "landed_cost")):
        return None
    key = str(step.get("step_id") or "quote")
    try:
        from core.assignment_executor import _document_quote_receipt_summaries
        summaries = _document_quote_receipt_summaries(
            {"result_step_ids": [key]},
            {"previous_results": {key: result}},
        )
    except Exception:  # noqa: BLE001 — unreadable quotes are omitted
        return None
    if not isinstance(summaries, list) or len(summaries) != 1:
        return None
    summary = summaries[0]
    if not isinstance(summary, list):
        return None
    lines: List[str] = []
    for line in summary:
        if not isinstance(line, str):
            return None
        if not line.strip():
            continue
        if len(line) > _QUOTE_REVIEW_LINE_LIMIT:
            return None
        lines.append(line)
        if len(lines) > _QUOTE_REVIEW_MAX_LINES:
            return None
    return lines or None


def assignment_projection(assignment: Dict[str, Any]) -> Dict[str, Any]:
    """Bounded read model — no raw source content or secrets."""
    if not isinstance(assignment, dict):
        return {}
    source_steps = assignment.get("steps") or []
    source_ids = {
        str(step.get("step_id"))
        for step in source_steps
        if isinstance(step, dict)
        and step.get("status") == "superseded"
        and step.get("required") is False
        and step.get("historical_source_replaced_by")
    }
    historical_ids = (
        set(downstream_step_ids(assignment, source_ids))
        if source_ids else set())
    steps = []
    for step in source_steps:
        status = step.get("status")
        recovery = {
            "applied": "terminal",
            "skipped": "terminal",
            "cancelled": "terminal",
            "superseded": "terminal",
            "failed": "terminal_failed",
            "awaiting_approval": "awaiting_approval",
            "waiting": "waiting_for_event",
            "uncertain": "uncertain_requires_reconciliation",
            "running": "safe_to_reenter_under_claim",
            "pending": "safe_to_resume",
        }.get(status, "unknown")
        step_view = {
            "step_id": step.get("step_id"),
            "title": step.get("title"),
            "operation_type": step.get("operation_type"),
            "adapter": step.get("adapter"),
            "depends_on": list(step.get("depends_on") or []),
            "required": bool(step.get("required", True)),
            "effect": step.get("effect"),
            "status": status,
            "recovery_class": recovery,
            "operation_id": step.get("operation_id"),
            "attempts": int(step.get("attempts") or 0),
            "result_summary": (
                (step.get("result") or {}).get("summary")
                if isinstance(step.get("result"), dict) else None),
            "result_value": (
                (step.get("result") or {}).get("value")
                if isinstance(step.get("result"), dict) else None),
            "result_unit": (
                (step.get("result") or {}).get("unit")
                if isinstance(step.get("result"), dict) else None),
            "readiness": (
                step.get("readiness")
                if isinstance(step.get("readiness"), dict) else None),
            "result_measure": (
                (step.get("result") or {}).get("measure")
                if isinstance(step.get("result"), dict) else None),
            "prior_result_count": len(step.get("prior_results") or []),
            "artifact_revision": step.get("artifact_revision"),
            "gap_ids": list(step.get("gap_ids") or []),
            "waiting": copy.deepcopy(step.get("waiting") or {}),
            "verified_reply_source_bound": bool(
                step.get("status") == "waiting" and step.get("verified_source_binding")),
            "external_response": copy.deepcopy(
                step.get("external_response") or {}),
            "approval_request": copy.deepcopy(
                step.get("approval_request") or {}),
            "standing_authority_receipt": copy.deepcopy(
                step.get("standing_authority_receipt") or {}),
            "failure": copy.deepcopy(step.get("failure") or {}),
        }
        if status == "awaiting_approval":
            from core.public_research import public_search_approval_preview

            research_preview = public_search_approval_preview(step)
            if research_preview is not None:
                step_view["public_search_preview"] = research_preview
        if status == "applied" and step.get("adapter") == "external.research":
            from core.public_research import public_search_result_evidence

            research_evidence = public_search_result_evidence(step)
            if research_evidence is not None:
                step_view["public_search_evidence"] = research_evidence
        if status == "applied" and str(step.get("step_id")) in historical_ids:
            step_view["historical_result"] = True
        row_scope = _projected_row_scope(step)
        if row_scope is not None:
            step_view["row_scope"] = row_scope
        aggregate_proof = _projected_aggregate_proof(step)
        if aggregate_proof is not None:
            step_view["aggregate_proof"] = aggregate_proof
        discount_dates = _projected_discount_dates(step)
        if discount_dates is not None:
            step_view["discount_dates"] = discount_dates
        price_proof = _projected_price_proof(step)
        if price_proof is not None:
            step_view["price_proof"] = price_proof
        if proof := _projected_read_review(step):
            step_view.update(proof)
        formula_proof = _projected_formula_proof(step)
        if formula_proof is not None:
            step_view["formula_proof"] = formula_proof
        reviewed_freight = _projected_reviewed_freight(step)
        if reviewed_freight is not None:
            step_view["reviewed_freight"] = reviewed_freight
        manual_freight = _projected_manual_freight(step)
        if manual_freight is not None:
            step_view["manual_freight"] = manual_freight
        reviewed_quantity = _projected_reviewed_quantity(step)
        if reviewed_quantity is not None:
            step_view["reviewed_quantity"] = reviewed_quantity
        reviewed_service_price = (
            _projected_reviewed_service_price(step)
            if "historical_result" not in step_view else None
        )
        if reviewed_service_price is not None:
            step_view["reviewed_service_price"] = reviewed_service_price
        if "historical_result" not in step_view:
            quote_review_lines = _projected_quote_review_lines(step)
            if quote_review_lines is not None:
                step_view["quote_review_lines"] = quote_review_lines
        steps.append(step_view)
    sources = assignment.get("sources") or []
    mappings = []
    for raw in (assignment.get("teaching_snapshot") or {}).get(
            "field_mappings") or []:
        if not isinstance(raw, dict):
            continue
        mapping = dict(raw)
        mapped_sheet = str(mapping.get("sheet") or "")
        mapped_version = str(mapping.get("source_version") or "")
        binding = {}
        for source in sources:
            candidate = dict(source.get("binding") or {})
            if str(candidate.get("sheet") or "") != mapped_sheet:
                continue
            if mapped_version and str(
                    candidate.get("source_version") or "") != mapped_version:
                continue
            binding = candidate
            break
        columns = [
            str(column) for column in binding.get("columns") or []
            if str(column) and str(column) != "__sheet_row"
        ]
        mappings.append({
            "concept": str(mapping.get("concept") or ""),
            "sheet": mapped_sheet,
            "column": str(mapping.get("column") or ""),
            "unit": str(mapping.get("unit") or ""),
            "unit_authority": str(mapping.get("unit_authority") or ""),
            "required_unit": str(mapping.get("required_unit") or ""),
            "source_unit": str(mapping.get("source_unit") or ""),
            "source_unit_column": str(
                mapping.get("source_unit_column") or ""),
            "source_version": mapped_version,
            "revision": int(mapping.get("revision") or 1),
            "lesson_id": mapping.get("lesson_id"),
            "lesson_revision": mapping.get("lesson_revision"),
            "teaching_revision": str(
                (assignment.get("teaching_snapshot") or {}).get(
                    "revision") or ""),
            "source": binding.get("source"),
            "dataset_name": binding.get("dataset_name"),
            "external_id": binding.get("external_id"),
            "available_columns": columns,
            "numeric_columns": list(binding.get("numeric_columns") or []),
            "correctable": bool(binding) and assignment.get(
                "status") != "cancelled",
        })
    return {
        "assignment_id": assignment.get("assignment_id"),
        "objective": assignment.get("objective"),
        "employee_id": assignment.get("employee_id"),
        "workspace_id": assignment.get("workspace_id"),
        "plan_revision": assignment.get("plan_revision"),
        "status": assignment.get("status"),
        "teaching_revision": (
            (assignment.get("teaching_snapshot") or {}).get("revision")),
        "teaching_fingerprint": (
            (assignment.get("teaching_snapshot") or {}).get("fingerprint")),
        "teaching_history": copy.deepcopy(
            assignment.get("teaching_history") or []),
        "effective_lesson_ids": [
            {
                "id": str(item.get("id") or ""),
                "revision": int(item.get("revision") or 1),
            }
            for item in (assignment.get("teaching_snapshot") or {}).get(
                "effective_lesson_ids") or []
            if isinstance(item, dict) and item.get("id")
        ][:40],
        "mappings": mappings,
        "mapping_history": copy.deepcopy(
            assignment.get("mapping_history") or []),
        "business_requirements": business_requirement_views(assignment),
        "deliverables": copy.deepcopy(
            assignment.get("deliverables") or []),
        "sources": copy.deepcopy(assignment.get("sources") or []),
        "authorized_actions": list(assignment.get("authorized_actions") or []),
        "standing_authority": copy.deepcopy(
            assignment.get("standing_authority")),
        "budget": copy.deepcopy(assignment.get("budget") or {}),
        "steps": steps,
        "created_at": assignment.get("created_at"),
        "updated_at": assignment.get("updated_at"),
        "completed_at": assignment.get("completed_at"),
    }
