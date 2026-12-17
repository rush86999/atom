from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone

from sqlalchemy import update

from core.learning_llm_router import LearningBasedRouter, RoutingFeedback
from core.models import LLMRoutingFeedback
from core.llm.capability_profiles import reset_capability_evidence_cache


def _field(obj, name):
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _valid_at(value):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    return True


def _valid_history(events, run_id, attempt_id, generation_id, current_revision):
    if (
        not isinstance(current_revision, int)
        or isinstance(current_revision, bool)
        or current_revision < 0
    ):
        raise ValueError("invalid supervisor history")
    previous_revision = 0
    for index, event in enumerate(events):
        if not isinstance(event, Mapping):
            raise ValueError("invalid supervisor history")
        if (
            event.get("run_id") != run_id
            or event.get("attempt_id") != attempt_id
            or event.get("generation_id") != generation_id
        ):
            raise ValueError("invalid supervisor history")
        expected_action = "flag" if index % 2 == 0 else "withdraw"
        if event.get("action") != expected_action:
            raise ValueError("invalid supervisor history")
        revision = event.get("revision")
        if (
            not isinstance(revision, int)
            or isinstance(revision, bool)
            or revision < 1
            or revision <= previous_revision
            or revision > current_revision
        ):
            raise ValueError("invalid supervisor history")
        reviewer_id = event.get("reviewer_id")
        if not isinstance(reviewer_id, str) or not reviewer_id.strip():
            raise ValueError("invalid supervisor history")
        if not _valid_at(event.get("at")):
            raise ValueError("invalid supervisor history")
        reason = event.get("reason")
        if not isinstance(reason, str) or not (1 <= len(reason.strip()) <= 300):
            raise ValueError("invalid supervisor history")
        previous_revision = revision
    return list(events)


def _history(events):
    return [
        {
            "reviewer_id": event.get("reviewer_id"),
            "at": event.get("at"),
            "reason": event.get("reason"),
            "action": event.get("action"),
            "revision": event.get("revision"),
        }
        for event in events
    ]


def review_model(
    db,
    actor,
    run_id,
    decisions,
    attempt_id,
    generation_id,
    *,
    action=None,
    reason=None,
    expected_revision=None,
):
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("invalid run_id")
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        raise ValueError("invalid attempt_id")
    if not isinstance(generation_id, str) or not generation_id.strip():
        raise ValueError("invalid generation_id")
    if not isinstance(decisions, (list, tuple)):
        raise ValueError("invalid decisions")
    if action is not None and action not in ("flag", "withdraw"):
        raise ValueError("invalid action")

    matches = [
        item for item in decisions
        if isinstance(item, Mapping)
        and item.get("generation_id") == generation_id
    ]
    if len(matches) != 1:
        raise ValueError("unlinked generation")
    selected = matches[0]
    if selected.get("state") != "reported":
        raise ValueError("response not reported")
    if selected.get("attempt_id") != attempt_id:
        raise ValueError("attempt does not match generation")
    provider = selected.get("provider")
    model = selected.get("model")
    profile = selected.get("profile")
    version = selected.get("version")
    for value in (provider, model, profile, version):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("incomplete reported response")

    reviewer_id = _field(actor, "id")
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        raise ValueError("invalid reviewer")
    tenant_id = _field(actor, "tenant_id")
    if tenant_id is None or not str(tenant_id).strip():
        raise ValueError("unlinked tenant")
    tenant_id = str(tenant_id)
    workspace_id = _field(actor, "workspace_id")
    if workspace_id is not None:
        workspace_id = str(workspace_id)

    rows = db.query(LLMRoutingFeedback).filter(
        LLMRoutingFeedback.tenant_id == tenant_id,
        LLMRoutingFeedback.routing_result_id == generation_id,
    ).populate_existing().limit(2).all()
    if len(rows) != 1:
        raise ValueError("unlinked generation")
    row = rows[0]
    if (
        row.routing_result_id != generation_id
        or str(row.tenant_id or "") != tenant_id
    ):
        raise ValueError("unlinked generation")
    stored = (
        dict(row.prompt_features)
        if isinstance(row.prompt_features, Mapping)
        else {}
    )

    feedback = RoutingFeedback(
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        routing_result_id=generation_id,
        model_id=model,
        provider_id=provider,
        capability_profile=profile,
        capability_profile_version=version,
        task_type=row.task_type,
        success=row.success,
        quality_satisfied=row.quality_satisfied,
        cost_within_budget=row.cost_within_budget,
    )
    binding_error = LearningBasedRouter._business_binding_error(
        row, stored, feedback,
    )
    if binding_error:
        raise ValueError(binding_error)

    raw = stored.get("supervisor_assessments")
    if raw is None:
        raw_events = []
    elif isinstance(raw, list):
        raw_events = raw
    else:
        raise ValueError("invalid supervisor history")
    current_revision = LearningBasedRouter._evaluation_revision(stored)
    events = _valid_history(
        raw_events, run_id, attempt_id, generation_id, current_revision,
    )

    if action is None:
        return {
            "revision": current_revision,
            "history": _history(events),
        }

    if not isinstance(reason, str):
        raise ValueError("invalid reason")
    trimmed_reason = reason.strip()
    if not (1 <= len(trimmed_reason) <= 300):
        raise ValueError("invalid reason")
    if (
        not isinstance(expected_revision, int)
        or isinstance(expected_revision, bool)
        or expected_revision < 0
    ):
        raise ValueError("invalid expected_revision")

    latest = events[-1] if events else None
    if expected_revision != current_revision:
        last_revision = (
            latest.get("revision")
            if latest is not None else -1
        )
        if (
            latest is not None
            and last_revision == current_revision
            and expected_revision == last_revision - 1
            and latest.get("reviewer_id") == reviewer_id
            and latest.get("action") == action
            and latest.get("reason") == trimmed_reason
            and latest.get("run_id") == run_id
            and latest.get("attempt_id") == attempt_id
            and latest.get("generation_id") == generation_id
        ):
            return {
                "revision": current_revision,
                "history": _history(events),
            }
        raise ValueError("stale revision")

    if latest is None:
        required_action = "flag"
    elif latest.get("action") == "flag":
        required_action = "withdraw"
    elif latest.get("action") == "withdraw":
        required_action = "flag"
    else:
        raise ValueError("invalid supervisor history")
    if action != required_action:
        raise ValueError("actions must alternate starting with flag")

    revision = current_revision + 1
    event = {
        "run_id": run_id,
        "attempt_id": attempt_id,
        "generation_id": generation_id,
        "reviewer_id": reviewer_id,
        "action": action,
        "reason": trimmed_reason,
        "at": datetime.now(timezone.utc).isoformat(),
        "revision": revision,
    }
    new_events = list(raw_events)
    new_events.append(event)
    new_stored = dict(stored)
    new_stored["supervisor_assessments"] = new_events
    new_stored["evaluation_revision"] = revision

    predicates = LearningBasedRouter._annotation_cas_predicates(
        db.get_bind().dialect.name,
        row,
        stored,
        feedback,
        business_binding=True,
    )
    if predicates is None:
        raise ValueError("invalid update predicates")
    result = db.execute(
        update(LLMRoutingFeedback)
        .where(*predicates)
        .values(prompt_features=new_stored)
        .execution_options(synchronize_session=False)
    )
    if getattr(result, "rowcount", None) != 1:
        db.rollback()
        raise ValueError("stale revision")
    db.expire(row)
    db.commit()
    reset_capability_evidence_cache()
    return {
        "revision": revision,
        "history": _history(new_events),
    }
