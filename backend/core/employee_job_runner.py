"""Continue an objective-started employee job after its evidence reads.

The initial employee proposal owns discovery: it chooses authorized evidence
reads. Once those reads are applied, this module hands the *observed evidence*
back to the same adaptation consumer. The model chooses supported business work
(or a targeted clarification); the existing compiler and AssignmentExecutor
remain the only owners of execution mechanics and effects.

No second lifecycle, queue or planner is introduced. The caller executes the
returned status, and every adoption is bound to the current task version and
the exact evidence observation that caused it.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Mapping, Optional

from core.employee_business_outcomes import (
    receiving_wait_purchase_order, verified_receiving_reply_version,
)


_VERBS = {
    "retrieve", "calculate", "present", "outbound", "send", "edit", "delete",
}
_TERMINAL = {"completed", "cancelled", "failed"}


def _json_identity(value: Any) -> str:
    try:
        text = json.dumps(value, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def _consumed_observation_ids(assignment: Mapping[str, Any]) -> set:
    consumed = set()
    for history in assignment.get("patch_history") or []:
        if not isinstance(history, Mapping):
            continue
        for observed in history.get("observations") or []:
            if isinstance(observed, Mapping):
                value = (
                    observed.get("observation_id") or observed.get("id"))
            else:
                value = observed
            if value not in (None, ""):
                consumed.add(str(value))
    return consumed


def _is_business_step(step: Mapping[str, Any]) -> bool:
    adapter = str(step.get("adapter") or "")
    return adapter.startswith((
        "quote.", "invoice.", "action.", "assignment.", "deliverable.",
        "document.write", "presentation.", "outbound.",
    ))


def _evidence_observation(
    step: Mapping[str, Any], result: Mapping[str, Any],
) -> Optional[Dict[str, Any]]:
    """Hand accepted evidence to adaptation by its result contract.

    Tabular rows, structured objects and textual documents are registered
    evidence shapes. Business header names are deliberately not a filter: the
    model may map an unfamiliar table (Product/Units/ApprovedCost) onto the
    supported quote fields, and the compiler validates the concrete mapping.
    Terms/policy reads still reach the model as evidence; they simply do not
    make a capability ready by themselves.
    """
    if step.get("adapter") == "assignment.wait":
        # A settled wait is new input to the job, not a completed business
        # calculation. Only the accepted reply for this exact wait can wake
        # planning once; its durable observation identity handles replay.
        response = step.get("external_response")
        waiting_inputs = step.get("inputs") or {}
        verification = result.get("verification") or {}
        correlation = str(waiting_inputs.get("correlation_id") or "")
        if (not correlation or not isinstance(response, Mapping)
                or response.get("correlation_id") != correlation
                or verification.get("status") != "verified"):
            return None
        if response.get("receiving_record") is not None:
            if not verified_receiving_reply_version(step, result):
                return None
        elif verification.get("version") != correlation:
            return None
    elif _is_business_step(step):
        return None
    rows = result.get("rows")
    data = result.get("data")
    text = result.get("text")
    shape = ""
    columns: List[str] = []
    data_keys: List[str] = []
    if isinstance(rows, list) and rows and isinstance(rows[0], Mapping):
        shape = "tabular"
        columns = sorted(str(key) for key in rows[0])[:40]
    elif isinstance(data, Mapping) and data:
        shape = "structured"
        data_keys = sorted(str(key) for key in data)[:40]
    elif str(text or "").strip():
        shape = "text"
    if not shape:
        return None
    step_id = str(step.get("step_id") or "")
    operation_id = str(step.get("operation_id") or "")
    version = str(
        result.get("source_version") or result.get("version")
        or (result.get("verification") or {}).get("version") or "")
    observation_id = "evidence-" + _json_identity({
        "step_id": step_id,
        "operation_id": operation_id,
        "version": version,
        "result": {
            "rows": rows,
            "data": data,
            "text": text,
            "coverage": result.get("coverage"),
        },
    })
    return {
        "observation_id": observation_id,
        "kind": "evidence_result",
        "step_id": step_id,
        "shape": shape,
        "columns": columns,
        "data_keys": data_keys,
        "resource_id": str(result.get("resource_id") or ""),
        "source_refs": [{
            "resource_id": str(result.get("resource_id") or ""),
            "version": version,
        }] if result.get("resource_id") or version else [],
        "reason": (
            "the authorized evidence read completed and its accepted result "
            "is available for semantic mapping or missing-prerequisite "
            "diagnosis"),
    }


def evidence_observations(record: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Unconsumed accepted evidence results on the current assignment."""
    assignment = record.get("assignment") or {}
    consumed = _consumed_observation_ids(assignment)
    observations = []
    for step in assignment.get("steps") or []:
        if not isinstance(step, Mapping) or step.get("status") != "applied":
            continue
        result = step.get("result")
        if not isinstance(result, Mapping) or not result:
            continue
        observation = _evidence_observation(step, result)
        if observation is None:
            continue
        if observation["observation_id"] in consumed:
            continue
        observations.append(observation)
    observation = _connected_read_answer_observation(record)
    if observation is not None and observation["observation_id"] not in consumed:
        observations.append(observation)
    return observations


def _connected_read_answer_observation(record):
    assignment, revision = (
        record.get("assignment") or {},
        record.get("task_revision") or {},
    )
    provenance = assignment.get("provenance") or {}
    initial, questions = assignment.get("initial_questions"), revision.get("unresolved")
    if (
        assignment.get("steps")
        or assignment.get("sources")
        or assignment.get("status") in _TERMINAL
        or revision.get("authorization") == "cancelled"
    ):
        return None
    if (
        provenance.get("started_from") != "employee_objective"
        or not provenance.get("use_model")
        or "retrieve" not in (assignment.get("authorized_actions") or [])
        or not any(
            (view or {}).get("parameters_schema")
            for view in (action_views(assignment) or [])
        )
    ):
        return None
    if not (
        isinstance(initial, list)
        and len(initial) == 1
        and isinstance(initial[0], dict)
        and isinstance(questions, list)
        and len(questions) == 1
        and isinstance(questions[0], dict)
    ):
        return None
    original, answer = initial[0], questions[0]
    if (
        original.get("question") != answer.get("question")
        or original.get("concept") != answer.get("concept")
        or original.get("kind") != "business_decision"
        or answer.get("kind") != "business_decision"
    ):
        return None
    question_id, resolution = answer.get("question_id"), answer.get("resolution_value")
    if (
        answer.get("status") != "resolved"
        or not question_id
        or not isinstance(resolution, str)
        or not resolution.strip()
        or len(resolution) > 400
    ):
        return None
    return {
        "kind": "connected_read_answer",
        "question_id": question_id,
        "observation_id": _json_identity([question_id, resolution]),
    }


def receiving_wait_covers_prerequisites(
    assignment: Mapping[str, Any], prerequisites: List[Mapping[str, Any]],
) -> bool:
    """An exact open receiving wait already owns this missing role."""
    if len(prerequisites) != 1:
        return False
    pending = prerequisites[0]
    identity = pending.get("known_identities") or {}
    order = identity.get("purchase_order.po_id")
    if not (order and pending.get("operation") == "invoice_reconciliation"
            and pending.get("status") == "missing"
            and pending.get("missing") == ["receiving"]):
        return False
    for step in assignment.get("steps") or []:
        if step.get("adapter") != "assignment.wait" or step.get("status") != "waiting":
            continue
        waiting = step.get("waiting") or {}
        if (waiting.get("typed_binding") is True
                and receiving_wait_purchase_order(
                    assignment.get("business_requirements") or [],
                    correlation_id=str(waiting.get("correlation_id") or ""),
                    fact=str(waiting.get("fact") or ""),
                    subject=str(waiting.get("subject") or ""),
                ) == order):
            return True
    return False


def action_views(assignment: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Authorized registered external actions, without expanding authority."""
    from core.action_registry import action_registry
    from core.assignment_planner import _registered_action_effect
    from core.employee_connected_reads import connected_read_view

    views = []
    for raw in assignment.get("authorized_actions") or []:
        name = str(raw or "").strip()
        if not name or name in _VERBS:
            continue
        action = action_registry.get_action(name)
        if action is None:
            continue
        view = {
            "action": name,
            "effect": _registered_action_effect(action),
            "description": getattr(action, "description", "") or "",
        }
        connected_view = connected_read_view(action)
        if connected_view is not None:
            view["parameters_schema"] = connected_view["parameters_schema"]
        views.append(view)
    return views


def quote_lacks_freight_authority(
    assignment: Mapping[str, Any], context: Mapping[str, Any],
) -> bool:
    """Recognize an explicit, ready quote whose freight term is absent."""
    objective = str(context.get("objective") or "").lower().split()
    if ("quote" not in objective
            or context.get("ready_operations") != ["quote_calculation"]
            or context.get("missing_prerequisites")):
        return False

    from core.employee_money_terms import (
        ROLE_FREIGHT_AMOUNT, TermContractError, role_for_record,
    )

    terms = (assignment.get("teaching_snapshot") or {}).get("terms") or {}
    try:
        if any(
            role_for_record(value if isinstance(value, Mapping) else {}, key)
            == ROLE_FREIGHT_AMOUNT
            for key, value in terms.items()
        ):
            return False
        return not any(
            role_for_record(fact, fact.get("field_id"), fact.get("fact_id"),
                            fact.get("authority_ref")) == ROLE_FREIGHT_AMOUNT
            for fact in assignment.get("facts") or []
            if isinstance(fact, Mapping) and fact.get("evidence_state") == "established"
        )
    except TermContractError:
        # Unknown authority metadata must stay in the normal validation path.
        return False


def quote_lacks_tax_authority(
    assignment: Mapping[str, Any], context: Mapping[str, Any],
) -> bool:
    """Recognize an explicit, ready quote with no declared tax authority."""
    objective = str(context.get("objective") or "").lower().split()
    if ("quote" not in objective
            or context.get("ready_operations") != ["quote_calculation"]
            or context.get("missing_prerequisites")):
        return False

    from core.employee_money_terms import has_declared_tax_authority

    return not has_declared_tax_authority(assignment)


def missing_prerequisite_question(
    target: Mapping[str, Any],
) -> Optional[Dict[str, Any]]:
    """One actionable obligation from the capability's declared missing roles.

    Accepts the assignment or the bounded reasoning context. This is the
    deterministic no-progress floor, not model discovery: it runs only when
    the model retains/fails while a declared capability is missing a
    prerequisite, so the job cannot silently abandon the objective.
    """
    if "missing_prerequisites" in target:
        missing = [
            dict(item) for item in (
                target.get("missing_prerequisites") or [])
            if isinstance(item, Mapping)
        ]
    else:
        from core.employee_proposal import operation_capabilities

        missing = [
            {
                "operation": item.get("operation"),
                "label": item.get("label") or item.get("operation"),
                "status": item.get("status"),
                "missing": list(item.get("missing") or []),
                "question_hint": item.get("question_hint") or "",
                "known_identities": dict(
                    item.get("known_identities") or {}),
                "evidence": list(item.get("evidence") or []),
            }
            for item in operation_capabilities(target)
            if str(item.get("status") or "") in ("missing", "ambiguous")
        ]
    provenance = target.get("provenance")
    if not isinstance(provenance, Mapping):
        provenance = {}
    stored_intent = provenance.get("output_intent")
    if stored_intent is None and "missing_prerequisites" in target:
        stored_intent = target.get("output_intent")
    quote_record = provenance.get("requested_quote_lines")
    requester_lines = bool(target.get("quote_lines")) or (
        bool(quote_record.get("lines"))
        if isinstance(quote_record, Mapping) else bool(quote_record)
    ) or bool(provenance.get("quote_lines"))
    unresolved = any(
        isinstance(item, Mapping)
        and str(item.get("status") or "") not in (
            "satisfied", "resolved", "completed", "closed",
            "cancelled", "dismissed", "superseded")
        for item in (target.get("business_requirements") or [])
    )
    if (stored_intent == "source_text_document"
            and not requester_lines and not unresolved):
        missing = [
            item for item in missing
            if not (
                str(item.get("operation") or "") == "quote_calculation"
                and list(item.get("missing") or []) == ["tabular price rows"])
        ]
    if not missing:
        return None
    chosen = next(
        (item for item in missing
         if item.get("known_identities") and item.get("question_hint")),
        missing[0],
    )
    roles = list(chosen.get("missing") or [])
    hint = str(chosen.get("question_hint") or "").strip()
    if not hint:
        hint = (
            "Which authorized source contains the missing "
            + ", ".join(roles)
            + " evidence needed for this objective?")
    known = dict(chosen.get("known_identities") or {})
    subject = (
        known.get("purchase_order.po_id")
        or known.get("receiving.po_id")
        or known.get("invoice.po_id"))
    evidence_steps = [
        str(item.get("step_id"))
        for item in chosen.get("evidence") or []
        if isinstance(item, Mapping) and item.get("step_id")
    ]
    return {
        "kind": "missing_evidence",
        "item": chosen.get("label") or chosen.get("operation"),
        "question": hint,
        "concept": chosen.get("operation"),
        "operation": chosen.get("operation"),
        "missing_roles": roles,
        "subject": subject or None,
        "known_identities": known,
        "evidence_step_ids": evidence_steps,
        "reason": (
            "the accepted evidence does not satisfy the required role(s): "
            + ", ".join(roles)),
        "next_action": (
            "Authorize or name the source that contains the missing "
            "business record."),
        "next_retrieval": hint,
        "inputs": {
            "operation": chosen.get("operation"),
            "missing": roles,
            "known_identities": known,
            "evidence_step_ids": evidence_steps,
        },
    }


def scoped_missing_roles(
    chosen: Mapping[str, Any], clarification: Any,
) -> List[str]:
    """The declared role(s) one clarification explicitly asks for.

    A capability may be missing several declared roles at once. The proposal's
    ``missing_roles`` is the only narrowing signal; it is intersected with the
    capability contract so the model can never settle an undeclared role. No
    substring inference is made from human wording, which could name the
    capability ("invoice reconciliation") while requesting another role.
    Without a valid explicit scope the full declared set stays in force, so an
    ambiguous question under-settles rather than settling too much.
    """
    roles = [
        str(role) for role in chosen.get("missing") or []
        if str(role).strip()
    ]
    supplied = (
        clarification.get("missing_roles")
        if isinstance(clarification, Mapping) else None)
    if not isinstance(supplied, (list, tuple)) or not supplied:
        return roles
    requested: List[str] = []
    for raw in supplied:
        role = str(raw or "").strip()
        if role not in roles:
            # An undeclared/typoed role makes the explicit scope untrustworthy.
            return roles
        if role not in requested:
            requested.append(role)
    return requested or roles


def capability_roles_satisfied(
    capability: Mapping[str, Any], roles: Sequence[str],
) -> bool:
    """Whether accepted evidence now supplies exactly the requested roles.

    The capability's role -> accepted-step mapping is the compiler-owned
    role binding. An empty role set keeps the legacy whole-capability
    readiness meaning, so older or broad questions are unchanged.
    """
    requested = [str(role) for role in roles or [] if str(role).strip()]
    ready = str(capability.get("status") or "") == "ready"
    if not requested:
        return ready
    role_map = (
        capability.get("roles")
        if isinstance(capability.get("roles"), Mapping) else {})
    if not role_map or any(role not in role_map for role in requested):
        # The capability does not publish role bindings for this granularity
        # (for example quote evidence). Keep whole-capability readiness.
        return ready
    return all(bool(role_map.get(role)) for role in requested)


def _source_binding_identity(source: Mapping[str, Any]) -> str:
    binding = source.get("binding") if isinstance(
        source.get("binding"), Mapping) else {}
    return "|".join(str(binding.get(key) or source.get(key) or "") for key in (
        "resource_id", "dataset_name", "source", "external_id",
        "source_version", "sheet"))


def _step_source_identity(step: Mapping[str, Any]) -> str:
    inputs = step.get("inputs") if isinstance(
        step.get("inputs"), Mapping) else {}
    binding = inputs.get("resource_binding") if isinstance(
        inputs.get("resource_binding"), Mapping) else {}
    return "|".join(str(binding.get(key) or "") for key in (
        "resource_id", "dataset_name", "source", "external_id",
        "source_version", "sheet"))


def unread_authorized_sources(
    assignment: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    """Authorized handles retained at creation but not yet read in this job."""
    read = {
        _step_source_identity(step)
        for step in assignment.get("steps") or []
        if isinstance(step, Mapping) and step.get("status") == "applied"
    }
    unread = []
    for source in assignment.get("sources") or []:
        if not isinstance(source, Mapping):
            continue
        identity = _source_binding_identity(source)
        if identity and identity not in read:
            unread.append(dict(source))
    return unread


def compile_evidence_read_patch(
    assignment: Mapping[str, Any],
    proposal: Mapping[str, Any],
    context: Mapping[str, Any],
) -> Dict[str, Any]:
    """Compile model-selected evidence reads from retained authorized handles."""
    from core.assignment_planner import _source_step
    from core.employee_patch import apply_plan_patch  # noqa: F401
    from core.employee_proposal import source_handle, validate_employee_proposal

    checked = validate_employee_proposal(proposal, context)
    if not checked["valid"]:
        raise ValueError("; ".join(checked["errors"]))
    normalized = checked["proposal"]
    connected_read_answer = context.get("connected_read_answer")
    if isinstance(connected_read_answer, Mapping):
        marker = dict(connected_read_answer)
        if (normalized.get("clarification")
                or assignment.get("steps")
                or assignment.get("sources")):
            raise ValueError(
                "connected read answer must not include clarification, "
                "steps, or sources")
        read_candidates = normalized.get("evidence_reads") or []
        if (len(read_candidates) != 1
                or not isinstance(read_candidates[0], Mapping)):
            raise ValueError(
                "connected read answer must select a single action read")
        read = dict(read_candidates[0])
        if any(read.get(key) for key in ("source_id", "source", "binding")):
            raise ValueError(
                "connected read answer must be a pure action read")
        name = str(read.get("action") or "").strip()
        if not name:
            raise ValueError(
                "connected read answer must name an action")
        authorized = assignment.get("authorized_actions") or []
        if "retrieve" not in authorized or name not in authorized:
            raise ValueError(
                f"action {name!r} is not in the retained authorized scope")
        from core.assignment_planner import _action_steps
        from core.action_registry import action_registry
        from core.employee_connected_reads import connected_read_view

        view = connected_read_view(action_registry.get_action(name))
        if view is None or view.get("action") != name:
            raise ValueError(
                f"registered action '{name}' is not an eligible connected read")
        steps = _action_steps([dict(read)], depends_on=[])
        if len(steps) != 1 or steps[0].get("operation_type") != "retrieve":
            raise ValueError(
                "connected read answer must compile to a single retrieve step")
        add_steps = [
            {
                key: step.get(key) for key in (
                    "step_id", "title", "operation_type", "adapter",
                    "depends_on", "inputs", "effect", "requires", "required")
                if step.get(key) is not None
            }
            for step in steps
        ]
        return {
            "selected": [{"action": name}],
            "patch": {
                "patch_id": _json_identity(marker),
                "base_task_version": int(context.get("task_version") or 0),
                "base_plan_revision": int(
                    assignment.get("plan_revision") or 1),
                "reason": (
                    "Read authorized connected action selected by the model"),
                "observations": [marker],
                "invalidate_steps": [],
                "remove_steps": [],
                "add_steps": add_steps,
                "update_steps": [],
                "add_facts": [],
                "set_requires": {},
            },
        }
    by_handle = {
        source_handle(source): dict(source)
        for source in assignment.get("sources") or []
        if isinstance(source, Mapping)
    }
    read_identities = {
        _step_source_identity(step)
        for step in assignment.get("steps") or []
        if isinstance(step, Mapping)
    }
    selected = []
    for read in normalized.get("evidence_reads") or []:
        handle = str(read.get("source_id") or "")
        source = by_handle.get(handle)
        if source is None:
            raise ValueError(
                f"selected source {handle!r} is not in the retained "
                "authorized scope")
        binding = source.get("binding") if isinstance(
            source.get("binding"), Mapping) else {}
        source = {**dict(binding), **source}
        if isinstance(source.get("binding"), Mapping):
            source.pop("binding", None)
        identity = _source_binding_identity(source)
        if identity in read_identities:
            continue
        read_identities.add(identity)
        selected.append(source)
    if not selected:
        return {"selected": [], "patch": None}
    existing_ids = [
        str(step.get("step_id") or "") for step in assignment.get("steps") or []
    ]
    index = len(existing_ids) + 1
    add_steps = []
    for source in selected:
        raw_step = _source_step(source, index)
        index += 1
        add_steps.append({
            key: raw_step.get(key) for key in (
                "step_id", "title", "operation_type", "adapter",
                "depends_on", "inputs", "effect", "requires", "required")
            if raw_step.get(key) is not None
        })
    return {
        "selected": [
            {"source_id": source_handle(source),
             "file_name": source.get("file_name")
             or source.get("original_file_name")
             or (source.get("binding") or {}).get("file_name")}
            for source in selected
        ],
        "patch": {
            "patch_id": "evidence-read-" + __import__("hashlib").sha256(
                "|".join(
                    sorted(source_handle(source) for source in selected)
                ).encode()).hexdigest()[:16],
            "base_task_version": int(context.get("task_version") or 0),
            "base_plan_revision": int(
                assignment.get("plan_revision") or 1),
            "reason": "Read additional authorized evidence selected by the model",
            "observations": [{
                "kind": "authorized_evidence_read",
                "model_selected": True,
                "source_ids": [
                    source_handle(source) for source in selected],
            }],
            "invalidate_steps": [],
            "remove_steps": [],
            "add_steps": add_steps,
            "update_steps": [],
            "add_facts": [],
            "set_requires": {},
        },
    }


def deterministic_unread_evidence_proposal(
    unread: Sequence[Mapping[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Read remaining authorized handles when the model selects nothing new.

    This is a bounded, labeled fallback inside the retained scope. It grants
    no permission and is never presented as model discovery.
    """
    from core.employee_proposal import MAX_EVIDENCE_READS, source_handle

    reads = []
    for index, source in enumerate(unread[:MAX_EVIDENCE_READS], start=1):
        handle = source_handle(source)
        if not handle:
            continue
        binding = source.get("binding") if isinstance(
            source.get("binding"), Mapping) else {}
        name = (
            source.get("file_name")
            or source.get("original_file_name")
            or binding.get("original_file_name")
            or handle)
        reads.append({
            "step_id": f"evidence-{index}",
            "title": f"Read {name}",
            "source_id": handle,
        })
    if not reads:
        return None
    return {
        "proposal_kind": "evidence_read",
        "reason": "Read remaining authorized evidence before asking the user",
        "evidence_reads": reads,
    }
