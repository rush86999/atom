"""Durable business-result requirements for employee jobs.

A wait has two independent facts: the missing evidence arrived, and the
dependent business result was actually verified. This module keeps the second
fact as an assignment-level requirement (not another workflow engine) and
derives its status from applied step receipts.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence


BUSINESS_RESULT_PROFILES: Dict[str, Dict[str, Any]] = {
    "quote_calculation": {
        "adapter": "quote.calculate",
        "label": "quote calculation",
        "subject_fields": (),
        # A generic local calculation can be unscoped, but it still needs a
        # verified result receipt.
        "identity_required": False,
    },
    "invoice_reconciliation": {
        "adapter": "invoice.reconcile",
        "label": "invoice reconciliation",
        "subject_fields": ("po_id", "invoice_id"),
        # Invoice reconciliation is a record-scoped result: without an exact
        # PO identity it must not become satisfied.
        "identity_required": True,
        # A legacy human subject names the PO; invoice identity is only
        # included when accepted evidence supplies it explicitly.
        "primary_subject_field": "po_id",
    },
}


def confirmed_lead_time(value: Any) -> Optional[str]:
    """Accept an explicit duration and preserve the supplier's day convention."""
    match = re.fullmatch(r"(0|[1-9][0-9]{0,3}) (business|calendar) days?",
                         str(value).strip(), flags=re.IGNORECASE)
    if not match:
        return None
    count, basis = match.groups()
    unit = "day" if count == "1" else "days"
    return f"{count} {basis.lower()} {unit}"


def quote_wait_steps(assignment: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    """Return current typed supplier obligations bound to quote calculation."""
    return [
        step for step in assignment.get("steps") or []
        if isinstance(step, Mapping)
        and step.get("adapter") == "assignment.wait"
        and step.get("status") not in {"cancelled", "superseded"}
        and (step.get("inputs") or {}).get("blocks_operation") == "quote_calculation"
        and (step.get("inputs") or {}).get("expected_answer_type") in {"price", "lead_time"}
    ]


def business_wait_answer_type(operation: str, fact: str, proposed: str) -> str:
    """Bind the receiving observation to the invoice reconciliation contract."""
    if operation == "invoice_reconciliation" and fact.strip().casefold() in {
        "receiving", "receiving quantity", "received_quantity",
    }:
        return "quantity"
    return proposed


def receiving_wait_purchase_order(
    requirements: Iterable[Mapping[str, Any]], *, correlation_id: str,
    fact: str, subject: str,
) -> str:
    """Return the exact PO from the durable invoice requirement for this wait."""
    if not correlation_id or business_wait_answer_type(
        "invoice_reconciliation", fact, "") != "quantity":
        return ""
    orders = set()
    for requirement in requirements:
        if (requirement.get("operation") == "invoice_reconciliation"
                and requirement.get("correlation_id") == correlation_id
                and requirement.get("fact") == fact):
            identity = requirement.get("subject_identity") or {}
            order = _canonical_identity(identity.get("po_id"))
            if order:
                orders.add(order)
    if len(orders) != 1:
        return ""
    order, = orders
    if subject == order:
        return order
    # The framing is display text. Preserve case and punctuation of the id.
    prefix = "purchase order "
    return order if subject[:len(prefix)].casefold() == prefix and (
        subject[len(prefix):] == order) else ""


def verified_receiving_reply_version(
    step: Mapping[str, Any], result: Mapping[str, Any],
) -> str:
    """Join the saved receiving observation to the exact accepted reply."""
    response = step.get("external_response") or {}
    receiving = response.get("receiving_record") or {}
    observation = result.get("data") or {}
    verification = result.get("verification") or {}
    correlation = (step.get("inputs") or {}).get("correlation_id")
    revision = response.get("material_sha256")
    if (correlation and response.get("correlation_id") == correlation
            and revision and revision == receiving.get("version")
            == observation.get("version") == verification.get("version")
            and verification.get("status") == "verified"
            and result.get("resource_id") == verification.get("resource_id")
            == f"external-reply:{correlation}"
            and receiving.get("po_id") and receiving.get("po_id") == observation.get("po_id")
            and receiving.get("received_quantity") not in (None, "")
            and receiving.get("received_quantity") == observation.get("received_quantity")):
        return str(revision)
    return ""


def result_profile(operation: Any) -> Optional[Dict[str, Any]]:
    return BUSINESS_RESULT_PROFILES.get(str(operation or "").strip())


def _bounded(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _normal(value: Any) -> str:
    """Legacy digest-only normalization; never used for identity matching."""
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def _canonical_identity(value: Any) -> str:
    """Opaque business identity: trim framing whitespace only.

    Punctuation, case, leading zeros and internal spacing are meaningful.
    No fuzzy prefix/substring or alphanumeric-collapse comparison is allowed.
    """
    return str(value if value is not None else "").strip()


def normalize_business_requirement(raw: Any) -> Dict[str, Any]:
    """Validate one durable result requirement against supported profiles."""
    if not isinstance(raw, Mapping):
        raise ValueError("a business requirement must be an object")
    operation = _bounded(raw.get("operation"), 80)
    profile = result_profile(operation)
    if profile is None:
        raise ValueError(
            f"unsupported business requirement operation {operation!r}")
    requirement_id = _bounded(raw.get("requirement_id"), 120)
    if not requirement_id:
        raise ValueError("a business requirement needs a durable id")
    adapter = _bounded(raw.get("receipt_adapter"), 80) or profile["adapter"]
    if adapter != profile["adapter"]:
        raise ValueError(
            f"business requirement {requirement_id} names the wrong receipt "
            f"adapter")
    subject = _bounded(raw.get("subject"), 200)
    subject_identity: Dict[str, str] = {}
    if "subject_identity" in raw:
        raw_identity = raw.get("subject_identity")
        if isinstance(raw_identity, Mapping):
            for key, value in raw_identity.items():
                namespace = _bounded(key, 80)
                canonical = _canonical_identity(value)
                if namespace and canonical:
                    subject_identity[namespace] = canonical[:200]
    elif subject and profile.get("primary_subject_field"):
        # Compatibility for a legacy requirement that only carries a human
        # subject: bind it to the profile's primary namespace, never to every
        # identity field. New compiler patches pass subject_identity
        # explicitly, including an empty map when evidence is ambiguous.
        subject_identity[str(profile["primary_subject_field"])] = subject
    return {
        "requirement_id": requirement_id,
        "operation": operation,
        "label": _bounded(raw.get("label"), 200) or profile["label"],
        "subject": subject,
        "subject_identity": subject_identity,
        "fact": _bounded(raw.get("fact"), 120),
        "correlation_id": _bounded(raw.get("correlation_id"), 120),
        "receipt_adapter": adapter,
        "subject_fields": list(profile["subject_fields"]),
        "identity_required": bool(profile.get("identity_required")),
        "required": True,
    }


def normalize_business_requirements(
    values: Optional[Iterable[Any]],
) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    seen = set()
    for raw in values or []:
        item = normalize_business_requirement(raw)
        if item["requirement_id"] in seen:
            raise ValueError(
                f"duplicate business requirement {item['requirement_id']}")
        seen.add(item["requirement_id"])
        normalized.append(item)
    return normalized


def requirement_id_for(
    *, operation: str, subject: str, correlation_id: str,
) -> str:
    digest = hashlib.sha256(json.dumps({
        "operation": operation,
        "subject": _normal(subject),
        "correlation_id": correlation_id,
    }, sort_keys=True).encode("utf-8")).hexdigest()[:20]
    return f"result-{operation}-{digest}"[:120]


def business_result_from_step(step: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """One verified business result from an applied step, if the step is one."""
    if str(step.get("status") or "") != "applied":
        return None
    adapter = str(step.get("adapter") or "")
    operation = next((
        name for name, profile in BUSINESS_RESULT_PROFILES.items()
        if profile["adapter"] == adapter), "")
    if not operation:
        return None
    result = step.get("result") if isinstance(step.get("result"), Mapping) else {}
    value = result.get("value")
    if value in (None, ""):
        return None
    verification = result.get("verification")
    if isinstance(verification, Mapping):
        status = str(verification.get("status") or "").lower()
        if status and status not in ("verified", "confirmed", "applied"):
            return None
    data = result.get("data") if isinstance(result.get("data"), Mapping) else {}
    identity = {
        field: _canonical_identity(data.get(field))
        for field in BUSINESS_RESULT_PROFILES[operation]["subject_fields"]
        if _canonical_identity(data.get(field))
    }
    return {
        "operation": operation,
        "adapter": adapter,
        "step_id": step.get("step_id"),
        "operation_id": step.get("operation_id"),
        "verified": True,
        "value": value,
        "unit": result.get("unit"),
        "subject_identity": identity,
        "source_version": result.get("source_version"),
        "verification": dict(verification) if isinstance(
            verification, Mapping) else None,
    }


def business_results_from_assignment(
    assignment: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for step in assignment.get("steps") or []:
        if isinstance(step, Mapping):
            result = business_result_from_step(step)
            if result is not None:
                results.append(result)
    return results


def bind_subject_identity(
    operation: str,
    known_identities: Optional[Mapping[str, Any]],
    *,
    subject: str = "",
) -> Dict[str, str]:
    """Bind exact namespaced identities from accepted operation evidence.

    Returns only values the evidence identifies unambiguously. A missing or
    conflicting namespace is omitted; callers then persist the requirement
    without that identity and completion stays fail-closed.
    """
    profile = result_profile(operation) or {}
    fields = tuple(profile.get("subject_fields") or ())
    if not fields or not isinstance(known_identities, Mapping):
        return {}
    candidates: Dict[str, List[str]] = {field: [] for field in fields}
    for key, value in known_identities.items():
        leaf = str(key or "").rsplit(".", 1)[-1].strip()
        if leaf not in candidates:
            continue
        canonical = _canonical_identity(value)
        if canonical and canonical not in candidates[leaf]:
            candidates[leaf].append(canonical)
    identity: Dict[str, str] = {}
    subject_value = _canonical_identity(subject)
    for field in fields:
        values = candidates[field]
        if len(values) == 1:
            identity[field] = values[0]
            continue
        if len(values) > 1:
            subject_matches = [
                value for value in values if value == subject_value
            ]
            if len(subject_matches) == 1:
                identity[field] = subject_matches[0]
                continue
            return {}
    return identity


def requirement_satisfied(
    requirement: Mapping[str, Any],
    results: Sequence[Mapping[str, Any]],
) -> bool:
    operation = str(requirement.get("operation") or "")
    profile = result_profile(operation) or {}
    required = requirement.get("subject_identity")
    required = dict(required) if isinstance(required, Mapping) else {}
    if not required and profile.get("identity_required"):
        # Record-scoped outcomes cannot be satisfied by a label or an empty
        # scope; the exact namespace must be bound first.
        return False
    # Every profile, including an unscoped one, still needs a matching
    # applied/verified result receipt below.
    for result in results:
        if not isinstance(result, Mapping):
            continue
        if str(result.get("operation") or "") != operation:
            continue
        if result.get("verified") is not True:
            continue
        observed = result.get("subject_identity")
        if required:
            if not isinstance(observed, Mapping):
                continue
            if not all(
                _canonical_identity(observed.get(namespace))
                == _canonical_identity(value)
                for namespace, value in required.items()
            ):
                continue
        return True
    return False


def business_requirement_views(
    assignment: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    requirements = assignment.get("business_requirements") or []
    results = business_results_from_assignment(assignment)
    views: List[Dict[str, Any]] = []
    for raw in requirements:
        if not isinstance(raw, Mapping):
            continue
        satisfied = requirement_satisfied(raw, results)
        waiting = next((
            step for step in assignment.get("steps") or []
            if isinstance(step, Mapping)
            and str(step.get("adapter") or "") == "assignment.wait"
            and str(step.get("status") or "") == "waiting"
            and str((step.get("waiting") or {}).get("correlation_id") or "")
            == str(raw.get("correlation_id") or "")
        ), None)
        if satisfied:
            next_action = None
        elif not (raw.get("subject_identity") or {}) and (
                result_profile(raw.get("operation")) or {}).get(
                    "identity_required"):
            next_action = (
                "The exact required business record is not yet identified; "
                "select or confirm the matching record.")
        elif waiting is not None:
            next_action = (
                f"Answer the authorized request for "
                f"{raw.get('fact') or 'the missing evidence'}.")
        elif raw.get("fact"):
            next_action = (
                "The external fact is recorded; "
                f"{raw.get('label') or raw.get('operation')} still needs "
                "completion.")
        else:
            next_action = (
                f"Complete the {raw.get('label') or raw.get('operation')}.")
        views.append({
            "requirement_id": raw.get("requirement_id"),
            "operation": raw.get("operation"),
            "label": raw.get("label"),
            "subject": raw.get("subject"),
            "subject_identity": dict(raw.get("subject_identity") or {}),
            "fact": raw.get("fact"),
            "correlation_id": raw.get("correlation_id"),
            "status": "satisfied" if satisfied else "unresolved",
            "next_action": next_action,
        })
    return views


def _exact_wait_text(value: Any) -> str:
    return value if isinstance(value, str) and value.strip() else ""


def _wait_reference_ids(step: Mapping[str, Any]) -> List[str]:
    references: List[str] = []
    for field in ("requires", "depends_on"):
        raw = step.get(field)
        if not isinstance(raw, (list, tuple)):
            continue
        for item in raw:
            if isinstance(item, str) and item:
                references.append(item)
            elif isinstance(item, Mapping):
                for key in ("step_id", "operation_id", "id"):
                    value = item.get(key)
                    if isinstance(value, str) and value:
                        references.append(value)
    return references


def _wait_block_values(
    step: Mapping[str, Any], waiting: Mapping[str, Any],
) -> List[str]:
    values: List[str] = []
    inputs = step.get("inputs")
    inputs = inputs if isinstance(inputs, Mapping) else {}
    for source, keys in (
        (waiting, ("blocks", "blocks_operation", "blocks_requirement",
                   "blocks_requirement_id")),
        (inputs, ("blocks_operation", "blocks_requirement",
                  "blocks_requirement_id", "blocks")),
    ):
        for key in keys:
            text = _exact_wait_text(source.get(key))
            if text and text not in values:
                values.append(text)
    return values


def retirable_wait_proofs(
    assignment: Mapping[str, Any],
    operations: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Waiting typed facts whose blocked business result is already proven.

    The proof is recomputed from the supplied durable snapshot only: applied
    verified receipts with a non-empty subject identity must satisfy exactly
    one matching requirement, and no other step may depend on the wait. A wait
    with an open gap, an accepted response, a non-waiting operation or missing
    compiler binding is never eligible. This function is pure; the caller
    retires the wait step and its recorded operation atomically under CAS.
    """
    steps = [
        step for step in assignment.get("steps") or []
        if isinstance(step, Mapping)
    ]
    operations_by_id: Dict[str, List[Mapping[str, Any]]] = {}
    for operation in operations or []:
        if not isinstance(operation, Mapping):
            continue
        operation_id = _exact_wait_text(operation.get("operation_id"))
        if operation_id:
            operations_by_id.setdefault(operation_id, []).append(operation)
    requirements = [
        requirement for requirement in
        assignment.get("business_requirements") or []
        if isinstance(requirement, Mapping)
    ]
    results = [
        result for result in business_results_from_assignment(assignment)
        if result.get("verified") is True and result.get("subject_identity")
        and (result.get("verification") or {}).get("status") in (
            "verified", "confirmed", "applied")
    ]
    proofs: List[Dict[str, Any]] = []
    for step in steps:
        if (str(step.get("adapter") or "") != "assignment.wait"
                or str(step.get("status") or "") != "waiting"
                or step.get("required") is False):
            continue
        step_id = _exact_wait_text(step.get("step_id"))
        if not step_id:
            continue
        if step.get("gap_ids") or step.get("external_response"):
            continue
        pointer_ids = [
            value for value in (
                _exact_wait_text(step.get("operation_id")),
                _exact_wait_text(step.get("wait_operation_id")),
            ) if value
        ]
        if not pointer_ids or len(set(pointer_ids)) != 1:
            continue
        operation_id = pointer_ids[0]
        operation_matches = operations_by_id.get(operation_id) or []
        if len(operation_matches) != 1:
            continue
        operation = operation_matches[0]
        if (str(operation.get("status") or "") != "waiting"
                or str(operation.get("step_id") or "") != step_id
                or str(operation.get("assignment_id") or "")
                != str(assignment.get("assignment_id") or "")
                or operation.get("adapter") not in (None, "assignment.wait")):
            continue
        waiting = operation.get("waiting")
        if not isinstance(waiting, Mapping):
            continue
        if waiting.get("typed_binding") is not True or waiting != step.get("waiting"):
            continue
        if waiting.get("event") != "external_fact":
            continue
        correlation = _exact_wait_text(waiting.get("correlation_id"))
        if not correlation:
            continue
        waiting_blocks = [
            value for value in (
                _exact_wait_text(waiting.get("blocks")),
                _exact_wait_text(waiting.get("blocks_operation")),
                _exact_wait_text(waiting.get("blocks_requirement")),
                _exact_wait_text(waiting.get("blocks_requirement_id")),
            ) if value
        ]
        if not waiting_blocks:
            continue
        block_values = _wait_block_values(step, waiting)
        references = {step_id, operation_id}
        if any(
            references & set(_wait_reference_ids(other))
            for other in steps
            if _exact_wait_text(other.get("step_id")) != step_id
        ):
            continue
        matching = []
        for requirement in requirements:
            operation_name = _exact_wait_text(requirement.get("operation"))
            requirement_id = _exact_wait_text(
                requirement.get("requirement_id"))
            if (not operation_name or not requirement_id
                    or not requirement.get("subject_identity")
                    or (step.get("inputs") or {}).get("blocks_operation") != operation_name
                    or _exact_wait_text(requirement.get("correlation_id"))
                    != correlation):
                continue
            if not all(
                value in (operation_name, requirement_id, requirement.get("label"))
                for value in block_values
            ):
                continue
            matching.append(requirement)
        if len(matching) != 1:
            continue
        requirement = matching[0]
        matching_results = [
            result for result in results
            if requirement_satisfied(requirement, [result])
        ]
        if len(matching_results) != 1:
            continue
        receipt = matching_results[0]
        receipt_operations = operations_by_id.get(receipt.get("operation_id")) or []
        if len(receipt_operations) != 1:
            continue
        receipt_operation = receipt_operations[0]
        if (receipt_operation.get("status") != "applied"
                or receipt_operation.get("assignment_id") != assignment.get("assignment_id")
                or receipt_operation.get("step_id") != receipt.get("step_id")
                or receipt_operation.get("adapter") != receipt.get("adapter")):
            continue
        proofs.append({
            "step_id": step_id,
            "operation_id": operation_id,
            "requirement_id": str(
                requirement.get("requirement_id") or ""),
            "receipt_step_id": str(receipt.get("step_id") or ""),
            "receipt_operation_id": str(receipt.get("operation_id") or ""),
            "correlation_id": correlation,
            "blocked_operation": str(requirement.get("operation") or ""),
            "blocks": sorted(set(block_values)),
        })
    return proofs
