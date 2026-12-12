"""Versioned task-outcome and learning-event contracts."""

from __future__ import annotations

import copy
import re
import time
from typing import Any, Callable, Dict, List, Optional

CONTRACT_VERSION = 2
FAILURE_LAYERS = frozenset(
    {
        "intent",
        "discovery",
        "identity",
        "extraction",
        "comparison",
        "execution",
        "delivery",
        "unknown",
    }
)
FAILURE_OWNERS = frozenset(
    {"capability", "configuration", "task_data", "model", "delivery", "unknown"}
)
LEARNING_LAYERS = ("general_capability", "user_business_configuration", "task_evidence")


def _tri_state(value: Any) -> Optional[bool]:
    if value is True or value is False:
        return value
    return None


def _bounded_text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _copy_dict(value: Any) -> Dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _copy_ref(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    keys = (
        "kind",
        "file_name",
        "resource_id",
        "content_hash",
        "evidence_kind",
        "addresses_requested",
        "criterion_ids",
        "source",
    )
    ref = {key: value[key] for key in keys if key in value}
    # SCOPE BINDING SURVIVES SETTLEMENT (round-10 verifier findings): the
    # planner lane stamps what it searched (action/query/paths/
    # match_count/coverage, service scopes) into its evidence refs, and
    # this whitelist used to DROP every one of those keys — the durable
    # receipt settled as an opaque {"kind": "documents"}, so acceptance
    # could not check evidence or relevance and had to trust a boolean.
    # Bounded copy: a receipt row is a record, not a store.
    for key in ("action", "query", "coverage", "service"):
        if value.get(key) is not None:
            ref[key] = _bounded_text(value[key], 300)
    # CALCULATION IDENTITY SURVIVES SETTLEMENT (J5-r18 finding, same
    # collapse class as the round-10 documents refs): the owner
    # correction demanded BOTH identifiers on the settled ref — the op
    # id is the lifecycle's attribution, the result_id the engine's
    # citation for reply agreement; policy_id names the evaluated
    # expression. This whitelist silently stripped all three.
    for key in ("operation_id", "result_id", "policy_id"):
        if value.get(key) is not None:
            ref[key] = _bounded_text(value[key], 120)
    # CANVAS MUTATION IDENTITY SURVIVES SETTLEMENT (verifier review
    # defect 3, 84143bdd8): the audit row id is the write's durable
    # attribution; canvas_id names what was written.
    for key in ("canvas_id", "audit_id"):
        if value.get(key) is not None:
            ref[key] = _bounded_text(value[key], 120)
    match_count = value.get("match_count")
    if isinstance(match_count, int) and not isinstance(match_count, bool):
        ref["match_count"] = match_count
    paths = value.get("paths")
    if isinstance(paths, list) and paths:
        ref["paths"] = [str(p)[:200] for p in paths[:10] if str(p).strip()]
    return ref


def _normalise_tool(value: Any) -> Dict[str, Any]:
    tool = _copy_dict(value)
    return {
        "tool": _bounded_text(tool.get("tool") or "unknown", 120),
        "verified": _tri_state(tool.get("verified")),
        "outcome": _bounded_text(tool.get("outcome"), 500),
        "required": bool(tool.get("required", True)),
        "evidence_refs": [
            _copy_ref(ref) for ref in (tool.get("evidence_refs") or [])
            if isinstance(ref, dict)
        ],
        "criterion_ids": list(tool.get("criterion_ids") or []),
        "failure_layer": tool.get("failure_layer"),
        "failure_owner": tool.get("failure_owner"),
    }


def _criterion_results(value: Any) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for item in value or []:
        if isinstance(item, dict):
            results.append(
                {
                    "criterion": _bounded_text(item.get("criterion"), 500),
                    "met": _tri_state(item.get("met")),
                    "verifier": _bounded_text(item.get("verifier"), 120),
                    "evidence_refs": [
                        _copy_ref(ref) for ref in (item.get("evidence_refs") or [])
                        if isinstance(ref, dict)
                    ],
                }
            )
    return results


def _normalise_objective_state(value: Any) -> Dict[str, Any]:
    state = _copy_dict(value)
    return {
        "goal": _bounded_text(state.get("goal") or state.get("objective"), 4000),
        "target_entities": [
            _bounded_text(item, 300)
            for item in state.get("target_entities") or []
            if str(item).strip()
        ],
        "requested_attributes": [
            _bounded_text(item, 200)
            for item in state.get("requested_attributes") or []
            if str(item).strip()
        ],
        "source_constraints": _copy_dict(state.get("source_constraints")),
        "authorized_actions": [
            _bounded_text(item, 120)
            for item in state.get("authorized_actions") or []
            if str(item).strip()
        ],
    }


def _normalise_gap(value: Any) -> Dict[str, Any]:
    gap = _copy_dict(value)
    return {
        "criterion_id": _bounded_text(
            gap.get("criterion_id") or gap.get("entity_id"), 300
        ),
        "status": _bounded_text(
            gap.get("status") or "unknown", 120
        ),
        "reasons": [
            _bounded_text(item, 200)
            for item in gap.get("reasons") or ([gap.get("reason")] if gap.get("reason") else [])
            if str(item).strip()
        ],
        "next_evidence_needed": _bounded_text(
            gap.get("next_evidence_needed"), 500
        ),
    }


def _normalise_implication(value: Any) -> Dict[str, Any]:
    implication = _copy_dict(value)
    return {
        "statement": _bounded_text(implication.get("statement"), 1000),
        "verification": _bounded_text(
            implication.get("verification") or "unknown", 120
        ),
        "evidence_refs": [
            _copy_ref(ref)
            for ref in implication.get("evidence_refs") or []
            if isinstance(ref, dict)
        ],
    }


def _normalise_action(value: Any) -> Dict[str, Any]:
    action = _copy_dict(value)
    return {
        "action_type": _bounded_text(
            action.get("action_type") or action.get("type") or "unknown", 120
        ),
        "criterion_id": _bounded_text(
            action.get("criterion_id") or action.get("entity_id"), 300
        ),
        "status": _bounded_text(action.get("status") or "unknown", 120),
        "authorized": action.get("authorized") is True,
        "applied": action.get("applied") is True,
        "required": bool(action.get("required", True)),
        "evidence_refs": [
            _copy_ref(ref)
            for ref in (
                action.get("evidence_refs")
                or [
                    {
                        "kind": "observation",
                        "source": {"observation_id": evidence_id},
                    }
                    for evidence_id in action.get("evidence_ids") or []
                ]
            )
            if isinstance(ref, dict)
        ],
    }


def _normalise_evidence_ledger(value: Any) -> Dict[str, Any]:
    ledger = _copy_dict(value)
    return {
        key: ledger[key]
        for key in (
            "known",
            "missing",
            "conflicting",
            "incomparable",
            "unverified",
            "covered",
            "total",
        )
        if key in ledger
    }


def build_task_outcome(
    *,
    objective: str,
    completion_criteria: Optional[List[Any]] = None,
    requested: Optional[Dict[str, Any]] = None,
    source_constraints: Optional[Dict[str, Any]] = None,
    authorized_actions: Optional[List[str]] = None,
    tool_outcomes: Optional[List[Dict[str, Any]]] = None,
    evidence_refs: Optional[List[Dict[str, Any]]] = None,
    delivery: Optional[Dict[str, Any]] = None,
    user_corrections: Optional[List[Dict[str, Any]]] = None,
    limitations: Optional[List[str]] = None,
    latency_s: Optional[float] = None,
    cost_usd: Optional[float] = None,
    objective_met: Optional[bool] = None,
    criterion_results: Optional[List[Dict[str, Any]]] = None,
    failure_layer: Optional[str] = None,
    failure_owner: Optional[str] = None,
    scope: Optional[Dict[str, Any]] = None,
    execution_id: Optional[str] = None,
    turn_id: Optional[str] = None,
    policy_version: Optional[str] = None,
    candidate_versions: Optional[Dict[str, Any]] = None,
    objective_state: Optional[Dict[str, Any]] = None,
    evidence_ledger: Optional[Dict[str, Any]] = None,
    gaps: Optional[List[Dict[str, Any]]] = None,
    implications: Optional[List[Dict[str, Any]]] = None,
    actions: Optional[List[Dict[str, Any]]] = None,
    calculation: Optional[Dict[str, Any]] = None,
    mutation: Optional[Dict[str, Any]] = None,
    business_requirements: Optional[List[Dict[str, Any]]] = None,
    business_results: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build one task outcome without treating delivery as task success."""
    delivery_data = _copy_dict(delivery)
    if "delivered" in delivery_data:
        delivery_data["delivered"] = _tri_state(delivery_data.get("delivered"))
    outcome: Dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "recorded_at": time.time(),
        "execution_id": execution_id,
        "turn_id": turn_id,
        "objective": _bounded_text(objective, 4000),
        "objective_state": _normalise_objective_state(
            objective_state or {"goal": objective}
        ),
        "objective_met": _tri_state(objective_met),
        "completion_criteria": list(completion_criteria or []),
        "criterion_results": _criterion_results(criterion_results),
        "requested": _copy_dict(requested),
        "source_constraints": _copy_dict(source_constraints),
        "authorized_actions": list(authorized_actions or []),
        "tool_outcomes": [_normalise_tool(tool) for tool in (tool_outcomes or [])],
        "evidence_refs": [
            _copy_ref(ref) for ref in (evidence_refs or [])
            if isinstance(ref, dict)
        ],
        "evidence_ledger": _normalise_evidence_ledger(evidence_ledger),
        "gaps": [_normalise_gap(item) for item in (gaps or []) if isinstance(item, dict)],
        "implications": [
            _normalise_implication(item)
            for item in (implications or [])
            if isinstance(item, dict)
        ],
        "actions": [
            _normalise_action(item)
            for item in (actions or [])
            if isinstance(item, dict)
        ],
        "calculation": _copy_dict(calculation),
        "mutation": _copy_dict(mutation),
        "business_requirements": [
            dict(item) for item in (business_requirements or [])
            if isinstance(item, dict)
        ],
        "business_results": [
            dict(item) for item in (business_results or [])
            if isinstance(item, dict)
        ],
        "delivery": delivery_data,
        "user_corrections": [_copy_dict(item) for item in (user_corrections or [])],
        "limitations": list(limitations or []),
        "latency_s": latency_s,
        "cost_usd": cost_usd,
        "scope": _copy_dict(scope),
        "policy_version": policy_version,
        "candidate_versions": _copy_dict(candidate_versions),
        "learning_layers": {
            "general_capability": {
                "policy_version": policy_version,
                "candidate_versions": _copy_dict(candidate_versions),
            },
            "user_business_configuration": {
                "scope": _copy_dict(scope),
            },
            "task_evidence": {
                "requested": _copy_dict(requested),
                "evidence_refs": [
                    _copy_ref(ref) for ref in (evidence_refs or [])
                    if isinstance(ref, dict)
                ],
                "evidence_ledger": _normalise_evidence_ledger(
                    evidence_ledger
                ),
                "gap_count": len(gaps or []),
                "corrections": list(user_corrections or []),
            },
        },
        "failure_layer": failure_layer,
        "failure_owner": failure_owner,
    }
    # DERIVE the objective verdict from the DECLARED criteria and their
    # verified evidence. The verifier already exists; without this write the
    # verified receipt stayed invisible to derive_success_kinds (objective
    # unknown) and the response settled as outcome=null. Unknown evidence
    # still stays unknown; only a concrete verifier verdict is persisted.
    #
    # Each criterion keeps ITS OWN verifier result. Distributing an aggregate
    # verdict onto every result turned a satisfied criterion into a failure
    # whenever a sibling criterion failed (2026-10-26 mixed-verifier control).
    if outcome.get("objective_met") is None and outcome.get(
            "completion_criteria"):
        if not outcome.get("criterion_results"):
            outcome["criterion_results"] = (
                _criterion_results_from_verifiers(outcome))
        try:
            _criteria_basis, _criteria_verdict = criteria_verdict(outcome)
        except Exception:  # noqa: BLE001 — verifier is fail-open
            _criteria_basis, _criteria_verdict = "criteria_unknown", None
        if _criteria_verdict is not None:
            outcome["objective_met"] = _criteria_verdict
    diagnosis = diagnose_failure(outcome)
    if diagnosis is not None:
        outcome["failure"] = diagnosis
    outcome["success_kinds"] = derive_success_kinds(outcome)
    return outcome


# ---------------------------------------------------------------------------
# TASK-NEUTRAL ACCEPTANCE-CRITERIA VERIFIERS (2026-09-24 review):
# completion depends on the task's DECLARED criteria, evaluated through
# this shared interface. Retrieval's evidence-identity rule is ONE
# registered verifier, not the contract's definition of success;
# calculation, scheduling, and mutation register their own.
# ---------------------------------------------------------------------------
CriteriaVerifier = Callable[[Dict[str, Any]], "bool | None"]

_VERIFIERS: Dict[str, CriteriaVerifier] = {}


def register_criteria_verifier(kind: str, fn: CriteriaVerifier) -> None:
    """Register the verifier for one criterion kind. A verifier returns
    True (criteria met, with evidence), False (explicitly not met), or
    None (UNKNOWN — insufficient evidence; unknown must stay unknown)."""
    _VERIFIERS[str(kind)] = fn


# TRUSTED ORIGINS (2026-09-24 review, carried into evaluation): naming
# a registered verifier in a payload must NOT be sufficient — the
# contract RE-COMPUTES the verdict from raw evidence and honors
# pre-computed results only when they AGREE, and expected/recomputed
# bases must declare origins this code recognizes.
TRUSTED_EXPECTED_ORIGINS = frozenset({
    "user_request",          # the requested result, from the user's words
    "verified_evidence",     # a value read from verified evidence
})
TRUSTED_RECOMPUTED_ORIGINS = frozenset({
    "deterministic_recompute",  # recomputed by deterministic code
})


def _cross_check_results(outcome: Dict[str, Any]) -> "bool | None":
    """Honor pre-computed criterion_results ONLY when a fresh verifier
    run over the SAME raw evidence agrees (code-enforced provenance — a
    payload claiming 'met' with a verifier name is cross-checked, not
    trusted)."""
    criteria = outcome.get("completion_criteria") or []
    kinds = [
        str(c.get("kind") if isinstance(c, dict) else c).strip().lower()
        for c in criteria
        if (c.get("kind") if isinstance(c, dict) else c)
    ]
    kinds = [k for k in kinds if k]
    results = [
        r for r in (outcome.get("criterion_results") or [])
        if isinstance(r, dict)
        and r.get("verifier") and str(r.get("verifier")) in _VERIFIERS
    ]
    if not results:
        return None
    for kind in kinds:
        fn = _VERIFIERS.get(kind)
        if fn is None:
            continue
        fresh = fn(outcome)
        claimed = [
            r.get("met") for r in results
            if str(r.get("verifier")) == kind or not kinds
        ]
        if claimed and fresh is not None and any(
                c != fresh for c in claimed if c is not None):
            return False  # payload disagrees with the recompute -> not met
    return None  # agreement established; final verdict from fresh runs


def criteria_verdict(outcome: Dict[str, Any]) -> "tuple[str, bool | None]":
    """(basis, verdict) for the outcome's declared criteria. Unknown
    criteria kinds and absent criteria return None — never a guess."""
    criteria = outcome.get("completion_criteria") or []
    kinds = {
        str(c.get("kind") if isinstance(c, dict) else c).strip().lower()
        for c in criteria
        if (c.get("kind") if isinstance(c, dict) else c)
    }
    results = [
        r for r in (outcome.get("criterion_results") or [])
        if isinstance(r, dict)
    ]
    # TRUSTED PROVENANCE ONLY (2026-09-24 review): pre-computed results
    # count only when a REGISTERED verifier produced them; a model
    # assertion of 'met' is an unverified claim -> unknown, never True.
    trusted = [
        r for r in results
        if r.get("verifier") and str(r.get("verifier")) in _VERIFIERS
    ]
    untrusted = len(results) - len(trusted)
    verdicts: list = []
    if trusted:
        # CODE-ENFORCED PROVENANCE: a fresh verifier run must agree with
        # the claimed results — naming a verifier is not sufficient.
        cross = _cross_check_results(outcome)
        if cross is False:
            return "provenance_mismatch", False
        if any(r.get("met") is False for r in trusted):
            return "criteria_not_met", False
        verdicts.append(
            True if (all(r.get("met") is True for r in trusted)
                     and not untrusted) else None
        )
    elif results:
        verdicts.append(None)
    if not kinds:
        return (
            ("criteria_not_declared", None)
            if not results
            else ("criteria_met", True)
            if verdicts[0] is True
            else ("criteria_unknown", None)
        )
    for kind in sorted(kinds):
        fn = _VERIFIERS.get(kind)
        if fn is None:
            if any(
                str(result.get("verifier") or "") == kind
                for result in trusted
            ):
                continue
            return f"no_verifier:{kind}", None
        verdicts.append(fn(outcome))
    if any(v is False for v in verdicts):
        return "criteria_not_met", False
    if any(v is None for v in verdicts):
        return "criteria_unknown", None
    return "criteria_met", True


def _criterion_results_from_verifiers(
    outcome: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """One result per declared criterion, from that criterion's verifier.

    The verifier interface returns a tri-state verdict per kind; it does not
    return an aggregate. Copying the aggregate onto every result made a
    satisfied criterion look failed whenever a sibling criterion failed. A
    kind with no registered verifier gets no manufactured result, so the
    overall verdict stays unknown rather than being guessed.
    """
    criteria = outcome.get("completion_criteria") or []
    evidence_refs = [
        _copy_ref(ref)
        for tool in outcome.get("tool_outcomes") or []
        if isinstance(tool, dict)
        for ref in tool.get("evidence_refs") or []
        if isinstance(ref, dict)
    ][:8]
    results: List[Dict[str, Any]] = []
    seen = set()
    for criterion in criteria:
        if isinstance(criterion, dict):
            kind = str(criterion.get("kind") or "").strip()
        else:
            kind = str(criterion or "").strip()
        key = kind.lower()
        if not kind or key in seen:
            continue
        seen.add(key)
        fn = _VERIFIERS.get(key)
        if fn is None:
            continue
        try:
            verdict = fn(outcome)
        except Exception:  # noqa: BLE001 — a verifier failure is unknown
            verdict = None
        results.append({
            "criterion": kind,
            "met": _tri_state(verdict),
            "verifier": kind,
            # The verifier returns a verdict, not per-criterion refs. Attach
            # the outcome's evidence only when it supports a met verdict.
            "evidence_refs": evidence_refs if verdict is True else [],
        })
    return results


def _retrieval_verifier(outcome: Dict[str, Any]) -> "bool | None":
    """Retrieval criteria: verified tool evidence whose identity
    addresses the request (file/resource/hash), as before — now one
    verifier among equals."""
    tools = [
        t for t in (outcome.get("tool_outcomes") or [])
        if isinstance(t, dict)
    ]
    if not tools:
        return None
    if any(t.get("verified") is False for t in tools):
        return False
    if not any(t.get("verified") is True for t in tools):
        return None
    return _has_verified_evidence(outcome, tools)


register_criteria_verifier("retrieval", _retrieval_verifier)
register_criteria_verifier("source_scoped_retrieval", _retrieval_verifier)


def _record_review_verifier(outcome: Dict[str, Any]) -> "bool | None":
    """A policy/record review is complete only when a decision was delivered.

    A verified file read is necessary evidence, not the review itself. The
    delivery record states both facts; a deterministic read (or a read-only
    render) must never certify the review obligation.
    """
    delivery = outcome.get("delivery") or {}
    if not isinstance(delivery, dict) or delivery.get("review_required") is not True:
        return None
    review = delivery.get("review_result")
    if isinstance(review, dict):
        # Task-defined contract, request-bound decision result. The platform
        # validates coverage/evidence/scope; it does not own the vocabulary.
        return review.get("ok") is True
    return delivery.get("review_delivered") is True


register_criteria_verifier("record_review", _record_review_verifier)


def _calculation_verifier(outcome: Dict[str, Any]) -> "bool | None":
    """Calculation criteria: a declared computed result whose inputs are
    traceable to verified evidence (both present -> True; declared but
    untraceable -> False; nothing declared -> None)."""
    calc = (outcome.get("calculation") or {})
    if not calc.get("computed"):
        return None
    computed = calc.get("computed")
    checks: list = []
    expected = calc.get("expected")
    if expected is not None:
        if calc.get("expected_origin") not in TRUSTED_EXPECTED_ORIGINS:
            return None  # untrusted expected basis — not checkable
        checks.append(str(computed) == str(expected))
    recomputed = calc.get("recomputed")
    if recomputed is not None:
        if calc.get("recomputed_origin") not in (
                TRUSTED_RECOMPUTED_ORIGINS):
            return None  # untrusted recomputation — not checkable
        checks.append(str(computed) == str(recomputed))
    if not checks:
        return None  # nothing checkable — unknown stays unknown
    return all(checks)


register_criteria_verifier("calculation", _calculation_verifier)


def _artifact_verified_verifier(outcome: Dict[str, Any]) -> "bool | None":
    """The required saved artifact was re-read and its identity recorded."""
    delivery = outcome.get("delivery") or {}
    if not isinstance(delivery, dict):
        return None
    if delivery.get("artifact_verified") is True:
        return bool(delivery.get("artifact_revision")
                    and delivery.get("artifact_sha256"))
    if delivery.get("artifact_verified") is False:
        return False
    return None


def _draft_saved_verifier(outcome: Dict[str, Any]) -> "bool | None":
    delivery = outcome.get("delivery") or {}
    if not isinstance(delivery, dict):
        return None
    if delivery.get("draft_saved") is True:
        return bool(delivery.get("draft_revision") or
                    delivery.get("draft_id"))
    if delivery.get("draft_saved") is False:
        return False
    mutation = outcome.get("mutation") or {}
    if mutation.get("readback_matched") is True and mutation.get("draft_id"):
        return True
    return None


def sent_record_confirmed_evidence(step: Dict[str, Any],
                                   result: Dict[str, Any]) -> "bool | None":
    """Explicit authoritative Sent Items confirmation, never acceptance.

    Minimum proof schema: a presence observation, at least one correlation
    identity for the governed operation/request, and at least one observed
    stable message identity. Every expected identity in each namespace must be
    present and match. A bare presence or operation flag is not enough, and a
    correct operation cannot cancel a wrong message id.
    """
    if not isinstance(result, dict):
        return None
    receipt = result.get("receipt") if isinstance(
        result.get("receipt"), dict) else {}
    outbound = receipt.get("outbound") if isinstance(
        receipt.get("outbound"), dict) else {}
    readback = result.get("readback")
    if not isinstance(readback, dict):
        readback = receipt.get("readback")
    if not isinstance(readback, dict):
        return None
    sent_items = readback.get("sent_items")
    if not isinstance(sent_items, dict):
        return None
    present = sent_items.get("present", sent_items.get("found"))
    if not isinstance(present, bool):
        return None

    def identity_map(values):
        # Stable provider/operation identities are non-empty strings. A
        # numeric/boolean/structured value is malformed evidence, not a
        # coercible match.
        return {
            key: value.strip() for key, value in values.items()
            if isinstance(value, str) and value.strip()
        }

    expected_correlation = identity_map({
        "operation_id": (
            step.get("operation_id") or result.get("operation_id")
            or receipt.get("operation_id")),
        "request_id": (
            step.get("request_id") or result.get("request_id")
            or receipt.get("request_id")),
    })
    expected_message = identity_map({
        "provider_ref": (
            result.get("provider_ref") or result.get("remote_id")
            or outbound.get("provider_ref") or outbound.get("remote_id")),
        "message_id": (
            result.get("message_id") or outbound.get("message_id")
            or receipt.get("message_id")),
    })
    expected_account = identity_map({
        "account": (
            result.get("account") or result.get("mailbox")
            or outbound.get("account") or outbound.get("mailbox")),
    })
    if not expected_correlation or not expected_message:
        # A presence observation needs both a governed operation/request and
        # an actual message identity to correlate.
        return None

    observed_correlation = identity_map({
        "operation_id": sent_items.get("operation_id"),
        "request_id": sent_items.get("request_id"),
    })
    observed_message = identity_map({
        "provider_ref": sent_items.get("provider_ref"),
        "message_id": (
            sent_items.get("message_id")
            or sent_items.get("internet_message_id")),
    })
    observed_account = identity_map({
        "account": sent_items.get("account") or sent_items.get("mailbox"),
    })
    if not observed_correlation or not observed_message:
        return None

    for key, value in expected_correlation.items():
        if key not in observed_correlation:
            return None
        if observed_correlation[key] != value:
            return False
    for key, value in expected_message.items():
        if key not in observed_message:
            return None
        if observed_message[key] != value:
            return False
    for key, value in expected_account.items():
        if key not in observed_account:
            return None
        if observed_account[key] != value:
            return False
    return present


def _business_result_verifier(outcome: Dict[str, Any]) -> "bool | None":
    """Every scoped business-result requirement has a verified receipt.

    This is additive to the legacy existential employee_result check: a
    quote receipt cannot satisfy an open invoice-reconciliation requirement.
    """
    from core.employee_business_outcomes import (
        normalize_business_requirement, requirement_satisfied,
    )

    criteria = [
        item for item in outcome.get("completion_criteria") or []
        if isinstance(item, dict)
        and str(item.get("kind") or "") == "business_result"
    ]
    if not criteria:
        return None
    requirements = {
        str(item.get("requirement_id") or ""): item
        for item in outcome.get("business_requirements") or []
        if isinstance(item, dict)
    }
    results = [
        item for item in outcome.get("business_results") or []
        if isinstance(item, dict)
    ]
    for criterion in criteria:
        requirement_id = str(criterion.get("requirement_id") or "")
        raw = requirements.get(requirement_id)
        if raw is None:
            return False
        try:
            requirement = normalize_business_requirement(raw)
        except ValueError:
            return False
        if not requirement_satisfied(requirement, results):
            return False
    return True


register_criteria_verifier("business_result", _business_result_verifier)


def _employee_result_verifier(outcome: Dict[str, Any]) -> "bool | None":
    """A business result exists: artifact, draft, or verified provider effect.

    Reading evidence is useful work but not the requested business result.
    This criterion stays unresolved until a concrete result is materialized.
    """
    delivery = outcome.get("delivery") or {}
    if not isinstance(delivery, dict):
        return None
    positives = (
        "artifact_verified", "draft_saved", "provider_accepted",
        "sent_record_confirmed", "delivery_confirmed",
        "calculation_verified",
    )
    if any(delivery.get(key) is True for key in positives):
        return True
    if any(delivery.get(key) is False for key in positives):
        return False
    return None


register_criteria_verifier("employee_result", _employee_result_verifier)


def _provider_accepted_verifier(outcome: Dict[str, Any]) -> "bool | None":
    """Provider acceptance — not recipient delivery and not merely a local
    dispatch attempt. The provider reference is required."""
    delivery = outcome.get("delivery") or {}
    if not isinstance(delivery, dict):
        return None
    if delivery.get("provider_accepted") is True:
        return bool(delivery.get("provider_ref"))
    if delivery.get("provider_accepted") is False:
        return False
    return None


def _sent_record_confirmed_verifier(outcome: Dict[str, Any]) -> "bool | None":
    delivery = outcome.get("delivery") or {}
    if not isinstance(delivery, dict):
        return None
    if delivery.get("sent_record_confirmed") is True:
        return True
    if delivery.get("sent_record_confirmed") is False:
        return False
    return None


def _delivery_confirmed_verifier(outcome: Dict[str, Any]) -> "bool | None":
    delivery = outcome.get("delivery") or {}
    if not isinstance(delivery, dict):
        return None
    if delivery.get("delivery_confirmed") is True:
        return True
    if delivery.get("delivery_confirmed") is False:
        return False
    return None


register_criteria_verifier("artifact_verified", _artifact_verified_verifier)
register_criteria_verifier("draft_saved", _draft_saved_verifier)
register_criteria_verifier("provider_accepted", _provider_accepted_verifier)
register_criteria_verifier("sent_record_confirmed",
                           _sent_record_confirmed_verifier)
register_criteria_verifier("delivery_confirmed", _delivery_confirmed_verifier)


def _required_work_complete_verifier(outcome: Dict[str, Any]) -> "bool | None":
    actions = [item for item in (outcome.get("actions") or [])
               if isinstance(item, dict) and item.get("required", True)]
    if not actions:
        return None
    return all(item.get("applied") is True for item in actions)


def _no_open_gaps_verifier(outcome: Dict[str, Any]) -> "bool | None":
    gaps = [item for item in (outcome.get("gaps") or [])
            if isinstance(item, dict)]
    if not gaps:
        return None
    return all(str(item.get("status") or "").lower() in (
        "resolved", "closed", "applied") for item in gaps)


register_criteria_verifier("required_work_complete",
                           _required_work_complete_verifier)
register_criteria_verifier("no_open_gaps", _no_open_gaps_verifier)


def _source_comparison_verifier(outcome: Dict[str, Any]) -> "bool | None":
    results = [
        result for result in (outcome.get("criterion_results") or [])
        if isinstance(result, dict)
        and result.get("verifier") == "source_comparison"
    ]
    if not results:
        return None
    if any(result.get("met") is False for result in results):
        return False
    if all(result.get("met") is True for result in results):
        return True
    return None


register_criteria_verifier("source_comparison", _source_comparison_verifier)


def _mutation_verifier(outcome: Dict[str, Any]) -> "bool | None":
    """Mutation criteria (edits, writes, scheduling): the declared
    change was confirmed by READBACK after the write."""
    mutation = (outcome.get("mutation") or {})
    matched = mutation.get("readback_matched")
    if isinstance(matched, bool):
        return bool(matched)
    requested = mutation.get("requested")
    if not requested:
        return None
    fields = (requested.get("fields") if isinstance(requested, dict)
              else None) or {}
    readback_fields = (mutation.get("readback") or {}).get("fields") or {}
    if not fields:
        return None
    for name, expected in fields.items():
        if name not in readback_fields:
            return False
        if str(readback_fields[name]) != str(expected):
            return False
    return True


register_criteria_verifier("mutation", _mutation_verifier)
register_criteria_verifier("scheduling", _mutation_verifier)


def _context_source_fulfillment_verifier(
    outcome: Dict[str, Any],
) -> "bool | None":
    """Context-backed fulfillment criterion (F-C2, 2026-10-17).

    The criterion is declared only when the outcome resolver completed
    the context-backed fulfillment — this verifier re-states the RECORDED
    shape it rests on: a verified ``context_assembly`` tool outcome whose
    evidence refs address the request as context sources. Reply wording
    is never consulted; a claimed criterion without the recorded shape
    is not met.
    """
    for tool in outcome.get("tool_outcomes") or []:
        if (not isinstance(tool, dict)
                or tool.get("tool") != "context_assembly"
                or tool.get("verified") is not True):
            continue
        refs = [r for r in (tool.get("evidence_refs") or [])
                if isinstance(r, dict)]
        if any(str(r.get("kind") or "") == "context_source"
               for r in refs):
            return True
    return False


register_criteria_verifier(
    "context_source_fulfillment", _context_source_fulfillment_verifier)


def _has_verified_evidence(outcome: Dict[str, Any], tools: List[Dict[str, Any]]) -> bool:
    evidence = outcome.get("evidence_refs") or []
    if any(
        ref.get("addresses_requested") is not False
        and (
            ref.get("addresses_requested") is True
            or ref.get("content_hash")
            or ref.get("resource_id")
            or ref.get("file_name")
        )
        for ref in evidence
        if isinstance(ref, dict)
    ):
        return True
    if any(
        tool.get("verified") is True
        and any(
            ref.get("addresses_requested") is not False
            for ref in tool.get("evidence_refs") or []
            if isinstance(ref, dict)
        )
        for tool in tools
    ):
        return True
    return any(
        item.get("met") is True
        and any(
            ref.get("addresses_requested") is not False
            for ref in item.get("evidence_refs") or []
            if isinstance(ref, dict)
        )
        for item in (outcome.get("criterion_results") or [])
        if isinstance(item, dict)
    )


def derive_success_kinds(outcome: Dict[str, Any]) -> Dict[str, Any]:
    """Return independent tri-state task, tool, and delivery results."""
    if not isinstance(outcome, dict):
        return {
            "task_success": None,
            "tool_success": None,
            "delivery_success": None,
            "task_success_basis": "invalid_contract",
        }

    tools = [item for item in (outcome.get("tool_outcomes") or []) if isinstance(item, dict)]
    delivery_value = _tri_state((outcome.get("delivery") or {}).get("delivered"))
    _cv_basis, _cv_verdict = criteria_verdict(outcome)
    if _cv_basis.startswith("no_verifier:") or _cv_basis == "criteria_unknown":
        return {
            "task_success": None,
            "tool_success": None,
            "delivery_success": delivery_value,
            "task_success_basis": _cv_basis,
        }
    _cv_basis, _cv_verdict = criteria_verdict(outcome)
    criteria_failed = _cv_verdict is False
    if tools:
        verified = [item.get("verified") for item in tools]
        if any(value is False for value in verified):
            tool_success: Optional[bool] = False
        elif all(value is True for value in verified):
            tool_success = True
        else:
            tool_success = None
    else:
        tool_success = None

    objective_value = _tri_state(outcome.get("objective_met"))
    corrections = outcome.get("user_corrections") or []
    if corrections:
        task_success: Optional[bool] = False
        basis = "user_correction"
    elif objective_value is False:
        task_success = False
        basis = "objective_not_met"
    elif delivery_value is False:
        task_success = False
        basis = "delivery_failed"
    elif criteria_failed:
        task_success = False
        basis = _cv_basis
    elif objective_value is None:
        task_success = None
        basis = "objective_unknown"
    elif delivery_value is not True:
        task_success = None
        basis = "delivery_unknown"
    elif tools and tool_success is False:
        task_success = False
        basis = "tool_failed"
    elif tools and tool_success is not True:
        task_success = None
        basis = "tool_unknown"
    elif _cv_verdict is True:
        task_success = True
        basis = _cv_basis
    elif not _has_verified_evidence(outcome, tools):
        task_success = None
        basis = "insufficient_evidence"
    elif _cv_basis not in ("criteria_not_declared",):
        task_success = None
        basis = _cv_basis
    else:
        task_success = True
        basis = "verified_evidence"

    return {
        "task_success": task_success,
        "tool_success": tool_success,
        "delivery_success": delivery_value,
        "task_success_basis": basis,
    }


def diagnose_task_failure(outcome: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """Diagnose a known unsuccessful task without guessing from silence."""
    if not isinstance(outcome, dict) or outcome.get("objective_met") is not False:
        return None
    if outcome.get("user_corrections"):
        return None
    text = str(outcome.get("objective") or "").lower()
    evidence = outcome.get("evidence_refs") or []
    constraints = outcome.get("source_constraints") or {}
    tools = outcome.get("tool_outcomes") or []
    if constraints and not evidence:
        layer, owner = "identity", "configuration"
    elif re.search(r"\b(compare|comparison|difference|versus|vs\.?|reconcile)\b", text):
        layer, owner = "comparison", "capability"
    elif re.search(r"\b(extract|parse|field|column|row|value)\b", text) and tools:
        layer, owner = "extraction", "task_data"
    elif re.search(r"\b(find|search|look\s+up|retrieve|read|fetch)\b", text):
        layer, owner = "discovery", "capability"
    elif tools:
        layer, owner = "execution", "capability"
    else:
        layer, owner = "intent", "capability"
    return {
        "layer": layer,
        "owner": owner,
        "basis": "inferred_from_failed_objective",
    }


def diagnose_failure(outcome: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """Classify only explicit failed or unknown terminal signals."""
    if not isinstance(outcome, dict):
        return None
    delivery = outcome.get("delivery") or {}
    if delivery.get("delivered") is False:
        return {
            "layer": "delivery",
            "owner": "delivery",
            "basis": "delivery_not_confirmed",
        }

    for tool in outcome.get("tool_outcomes") or []:
        if not isinstance(tool, dict) or tool.get("verified") is not False:
            continue
        layer = tool.get("failure_layer")
        owner = tool.get("failure_owner")
        if layer not in FAILURE_LAYERS:
            layer = "execution"
        if owner not in FAILURE_OWNERS:
            owner = "capability"
        return {
            "layer": layer,
            "owner": owner,
            "basis": "tool_verification_failed",
        }

    if outcome.get("objective_met") is not True and outcome.get("failure_layer"):
        layer = outcome.get("failure_layer")
        owner = outcome.get("failure_owner")
        if layer in FAILURE_LAYERS and owner in FAILURE_OWNERS:
            return {
                "layer": layer,
                "owner": owner,
                "basis": "explicit_terminal_signal",
            }
    inferred = diagnose_task_failure(outcome)
    if inferred is not None:
        return inferred
    return None


def merge_feedback_into_outcome(
    outcome: Dict[str, Any], feedback: Dict[str, Any]
) -> Dict[str, Any]:
    """Attach classified feedback without changing task evidence or policy."""
    merged = copy.deepcopy(outcome) if isinstance(outcome, dict) else {}
    corrections = list(merged.get("user_corrections") or [])
    classifications = list(merged.get("feedback_classifications") or [])
    if feedback.get("kind") in {"factual_correction", "preference", "execution_failure"}:
        corrections.append(
            {
                "kind": feedback.get("kind"),
                "confidence": feedback.get("confidence"),
                "supporting_text": _bounded_text(feedback.get("supporting_text"), 500),
                "destination": feedback.get("destination"),
                "evidence_refs": [
                    _copy_ref(ref) for ref in (feedback.get("evidence_refs") or [])
                    if isinstance(ref, dict)
                ],
                "recorded_at": time.time(),
            }
        )
    classifications.append(
        {
            "kind": feedback.get("kind"),
            "destination": feedback.get("destination"),
            "scope": feedback.get("scope", "turn"),
            "confidence": feedback.get("confidence"),
            "requires_review": bool(feedback.get("requires_review")),
            "recorded_at": time.time(),
        }
    )
    merged["user_corrections"] = corrections
    merged["feedback_classifications"] = classifications
    feedback_failure = {
        "factual_correction": ("extraction", "task_data"),
        "preference": ("configuration", "configuration"),
        "execution_failure": ("execution", "capability"),
        "strategy_improvement": ("intent", "capability"),
        "permission_instruction": ("intent", "configuration"),
    }.get(str(feedback.get("kind") or ""))
    if feedback_failure and not merged.get("failure"):
        merged["failure"] = {
            "layer": feedback_failure[0],
            "owner": feedback_failure[1],
            "basis": "classified_user_feedback",
        }
    merged["success_kinds"] = derive_success_kinds(merged)
    return merged


def attach_to_execution(
    execution_id: Optional[str], outcome: Dict[str, Any]
) -> bool:
    """Persist the outcome and its independent success kinds atomically."""
    if not execution_id:
        return False
    try:
        from core.database import get_db_session
        from core.models import AgentExecution

        with get_db_session() as db:
            row = db.query(AgentExecution).filter(AgentExecution.id == execution_id).first()
            if row is None:
                return False
            metadata = row.metadata_json if isinstance(row.metadata_json, dict) else {}
            metadata["task_outcome"] = outcome
            metadata["task_success_kinds"] = outcome.get("success_kinds") or derive_success_kinds(outcome)
            metadata["learning_event"] = {
                "event_type": "task_outcome",
                "contract_version": outcome.get("contract_version", CONTRACT_VERSION),
                "execution_id": execution_id,
            }
            row.metadata_json = metadata
            db.commit()
        return True
    except Exception:
        return False


def attach_feedback_to_execution(
    execution_id: Optional[str],
    feedback: Dict[str, Any],
    *,
    user_id: Optional[str] = None,
) -> bool:
    """Join a classified correction to the originating execution."""
    if not execution_id:
        return False
    try:
        from core.database import get_db_session
        from core.models import AgentExecution

        with get_db_session() as db:
            row = db.query(AgentExecution).filter(AgentExecution.id == execution_id).first()
            if row is None:
                return False
            metadata = row.metadata_json if isinstance(row.metadata_json, dict) else {}
            outcome = metadata.get("task_outcome")
            if not isinstance(outcome, dict):
                return False
            scoped_user = (outcome.get("scope") or {}).get("user_id")
            if user_id and scoped_user and str(scoped_user) != str(user_id):
                return False
            metadata["task_outcome"] = merge_feedback_into_outcome(outcome, feedback)
            metadata["task_success_kinds"] = metadata["task_outcome"]["success_kinds"]
            row.metadata_json = metadata
            db.commit()
        return True
    except Exception:
        return False


def build_assignment_outcome(
    assignment: Dict[str, Any],
    record: Optional[Dict[str, Any]] = None,
    *,
    state: Optional[str] = None,
) -> Dict[str, Any]:
    """Business-outcome verdict for an assignment-owned job.

    Completion is derived from declared criteria and durable receipts, not
    from a model's DONE text or the last step's status. A correct calculation
    with a failed delivery criterion remains unsatisfied; missing evidence
    remains unresolved, never silently green.
    """
    assignment = assignment if isinstance(assignment, dict) else {}
    record = record if isinstance(record, dict) else {}
    from core.employee_business_outcomes import (
        business_results_from_assignment,
    )
    business_requirements = [
        dict(item) for item in assignment.get("business_requirements") or []
        if isinstance(item, dict)
    ]
    business_results = business_results_from_assignment(assignment)
    steps = [step for step in (assignment.get("steps") or [])
             if isinstance(step, dict)]
    operations = {
        operation.get("operation_id"): operation
        for operation in (record.get("operations") or [])
        if isinstance(operation, dict)
    }
    tool_outcomes: List[Dict[str, Any]] = []
    evidence_refs: List[Dict[str, Any]] = []
    actions: List[Dict[str, Any]] = []
    delivery: Dict[str, Any] = {}
    calculation: Dict[str, Any] = {}
    for step in steps:
        operation = operations.get(step.get("operation_id")) or {}
        execution = operation.get("execution") or {}
        applied = step.get("status") == "applied"
        refs = [ref for ref in (step.get("evidence_refs") or [])
                if isinstance(ref, dict)]
        evidence_refs.extend(refs)
        tool_outcomes.append({
            "tool": step.get("adapter"),
            "verified": applied,
            "outcome": (
                execution.get("summary")
                or (step.get("failure") or {}).get("message") or ""),
            "required": bool(step.get("required", True)),
            "evidence_refs": refs,
        })
        actions.append({
            "action_type": step.get("operation_type"),
            "status": step.get("status"),
            "required": bool(step.get("required", True)),
            "authorized": (
                step.get("effect") != "external"
                or bool((step.get("approval") or {}).get("required"))),
            "applied": applied,
            "evidence_refs": refs,
        })
        result = step.get("result") if isinstance(step.get("result"), dict) else {}
        artifact = result.get("artifact")
        if isinstance(artifact, dict) and applied:
            delivery.update({
                "artifact_verified": bool(
                    artifact.get("sha256") and artifact.get("revision")),
                "artifact_revision": artifact.get("revision"),
                "artifact_sha256": artifact.get("sha256"),
            })
        if step.get("adapter") == "email.draft" and applied:
            delivery["draft_saved"] = True
            delivery["draft_revision"] = (
                (result.get("artifact") or {}).get("revision"))
        if step.get("effect") == "external" and applied:
            receipt = result.get("receipt") if isinstance(
                result.get("receipt"), dict) else {}
            outbound = receipt.get("outbound") if isinstance(
                receipt.get("outbound"), dict) else {}
            remote = result.get("remote_identity") if isinstance(
                result.get("remote_identity"), dict) else {}
            provider_state = str(
                result.get("provider_state")
                or outbound.get("provider_state") or "")
            if provider_state:
                accepted = provider_state.lower() in (
                    "sent", "accepted", "applied", "provider_accepted")
                delivery["provider_accepted"] = accepted
                delivery["provider_ref"] = (
                    result.get("provider_ref")
                    or outbound.get("provider_ref")
                    or outbound.get("remote_id")
                    or remote.get("provider_ref"))
            # Stronger observations stand on their own evidence. Neither is
            # inferred from provider acceptance; unobserved delivery stays
            # unknown instead of being asserted false.
            sent_record = sent_record_confirmed_evidence(step, result)
            if sent_record is not None:
                delivery["sent_record_confirmed"] = sent_record
        provenance = assignment.get("provenance") or {}
        authorized = assignment.get("authorized_actions") or []
        action = (step.get("inputs") or {}).get("action")
        if (len(steps) == 1 and applied and step.get("required", True)
                and provenance.get("started_from") == "employee_objective"
                and not (assignment.get("sources") or assignment.get("deliverables")
                         or assignment.get("business_requirements"))
                and not (provenance.get("requested_output")
                         or provenance.get("registered_employee_work"))
                and "retrieve" in authorized and "calculate" in authorized
                and action in authorized):
            from core.assignment_plan import _projected_read_review
            projected = _projected_read_review(step)
            if isinstance(projected, dict):
                calculation = {
                    "computed": projected.get("result_value"),
                    "unit": projected.get("result_unit"),
                    "verified": applied,
                    "step_id": step.get("step_id"),
                    "adapter": step.get("adapter"),
                }
        if result.get("value") is not None:
            calculation = {
                "computed": result.get("value"),
                "unit": result.get("unit"),
                "verified": applied,
                "step_id": step.get("step_id"),
                "adapter": step.get("adapter"),
            }
    if calculation.get("verified") and calculation.get("computed") not in (
            None, ""):
        delivery["calculation_verified"] = True
        delivery["calculated_value"] = calculation.get("computed")
    gaps: List[Dict[str, Any]] = []
    try:
        from core.task_lifecycle import open_unresolved_questions
        for question in open_unresolved_questions(record):
            gaps.append({
                "criterion_id": question.get("step_id") or "",
                "status": "open",
                "reasons": [question.get("reason")
                            or question.get("question")],
                "next_evidence_needed": question.get("next_retrieval")
                or question.get("next_action"),
            })
    except Exception:  # noqa: BLE001 — a read-only view must not crash
        pass
    for step in steps:
        if step.get("status") in ("failed", "uncertain"):
            gaps.append({
                "criterion_id": step.get("step_id"),
                "status": step.get("status"),
                "reasons": [
                    (step.get("failure") or {}).get("message")
                    or (step.get("failure") or {}).get("reason")],
                "next_evidence_needed": "retry or resolve the named gap",
            })
    outcome = build_task_outcome(
        objective=assignment.get("objective") or "",
        completion_criteria=assignment.get("completion_criteria") or [],
        authorized_actions=assignment.get("authorized_actions") or [],
        tool_outcomes=tool_outcomes,
        evidence_refs=evidence_refs,
        delivery=delivery,
        gaps=gaps,
        actions=actions,
        calculation=calculation,
        business_requirements=business_requirements,
        business_results=business_results,
        scope={
            "workspace_id": assignment.get("workspace_id"),
            "teaching_revision": (
                (assignment.get("teaching_snapshot") or {}).get("revision")),
            "plan_revision": assignment.get("plan_revision"),
        },
        objective_met=None,
    )
    basis, verdict = criteria_verdict(outcome)
    if verdict is True:
        state_verdict = "satisfied"
    elif verdict is False:
        state_verdict = "unsatisfied"
    else:
        state_verdict = "unresolved"
    return {
        "basis": basis,
        "verdict": verdict,
        "state": state_verdict,
        "declared_state": state or assignment.get("status"),
        "outcome": outcome,
    }
