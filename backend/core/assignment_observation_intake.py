"""Consume an already sealed provider observation for its exact bound wait."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

from sqlalchemy import update

from core.assignment_executor import AssignmentExecutor, AssignmentError
from core.assignment_observation_binding import (
    _PREFIX, observation_enrollment_digest, typed_reply_step, typed_wait_matches,
)
from core.goals.goal_run_service import GoalRunService
from core.goals.goal_service import GoalService
from core.models import GoalRun, TenantSetting
from core.task_lifecycle import TaskLifecycle, TaskLifecycleConcurrencyError, TaskLifecycleError
from core.workflow_event_observation import (
    Observation, ObservationError, claim_observation, is_assignment_reply_subject,
)

_REPLY_MARKER = re.compile(r"\[atom-reply:([A-Za-z0-9_-]{32})\]")


def is_bound_assignment_reply(observation):
    return is_assignment_reply_subject(observation.event["payload"].get("subject"))


def _project_answer(payload, kind):
    body = payload.get("body")
    if not isinstance(body, dict) or str(body.get("contentType", "")).lower() != "text":
        return None
    content = body.get("content")
    if not isinstance(content, str):
        return None
    first = content.lstrip().split("\n", 1)[0].strip()
    prefix = "Answer: "
    if not first.startswith(prefix):
        return None
    answer = first[len(prefix):].strip()
    if not answer or len(answer) > 400:
        return None
    if kind == "text":
        return answer
    if kind == "boolean" and answer.lower() in ("true", "false"):
        return answer.lower()
    if kind == "number" and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", answer):
        try:
            number = Decimal(answer)
        except InvalidOperation:
            return None
        if number.is_finite():
            return answer
    return None


async def admit_bound_assignment_observation(observation, arguments, *, sessions):
    """Use current source authority and the existing assignment reply ledger."""
    if not isinstance(observation, Observation):
        raise TaskLifecycleError("Verified observation is required")
    document = arguments["document"]
    payload = observation.event["payload"]
    subject = payload.get("subject")
    if not is_bound_assignment_reply(observation):
        return None
    markers = _REPLY_MARKER.findall(subject)
    if len(markers) != 1 or subject.count("[atom-reply:") != 1:
        return {"status": "ignored", "reason": "reply_marker_invalid"}
    key = _PREFIX + hashlib.sha256(markers[0].encode("ascii")).hexdigest()
    identity = document["identity"]
    tenant_id = identity["tenant_id"]
    with sessions() as db:
        stored = db.query(TenantSetting.id, TenantSetting.setting_value).filter_by(
            tenant_id=tenant_id, setting_key=key,
        ).one_or_none()
    if stored is None:
        return {"status": "ignored", "reason": "reply_binding_unavailable"}
    try:
        index = json.loads(stored.setting_value)
        binding = index.get("binding", index) if isinstance(index, dict) else {}
        expiry = datetime.fromisoformat(binding["expires_at"])
        bound_at = datetime.fromisoformat(binding["bound_at"])
        received_at = datetime.fromisoformat(observation.occurred_at)
    except (TypeError, ValueError, KeyError):
        return {"status": "ignored", "reason": "reply_binding_unavailable"}
    sender = payload.get("from")
    sender = sender.get("emailAddress") if isinstance(sender, dict) else None
    sender = sender.get("address") if isinstance(sender, dict) else None
    if (binding.get("key") != key or binding.get("binding_id") != stored.id
            or binding.get("scope") != identity
            or binding.get("connection_id") != document.get("connection_id")
            or binding.get("registration_id") != document.get("operation_id")
            or binding.get("registration_digest") != observation_enrollment_digest(document)
            or binding.get("event_type") != observation.event_type
            or not isinstance(sender, str) or sender.casefold() != binding.get("expected_sender")
            or any(stamp.tzinfo is None for stamp in (expiry, bound_at, received_at))
            or not bound_at <= received_at < expiry):
        return {"status": "ignored", "reason": "reply_binding_mismatch"}
    answer = _project_answer(payload, binding.get("answer_kind"))
    if answer is None:
        return {"status": "ignored", "reason": "reply_answer_incomplete"}

    run_id = binding["run_id"]

    def claim_source(db, original_run, *, replay_only=False):
        if (original_run.created_by != identity["user_id"]
                or original_run.tenant_id != tenant_id
                or original_run.workspace_id != identity["workspace_id"]):
            raise TaskLifecycleError("Original provider wait scope changed")
        lifecycle_record = (original_run.parameters or {}).get("task_lifecycle") or {}
        projected = (original_run.waiting_on or {}).get("assignment_wait") or {}
        if binding.get("step_id"):
            step = typed_reply_step(lifecycle_record.get("assignment"), binding["step_id"])
            if not step or step.get("verified_source_binding") != binding:
                raise TaskLifecycleError("Original typed provider wait binding changed")
            accepted = step.get("external_response") or {}
            if accepted.get("reply_id") != f"provider-observation:{observation.setting_id}":
                if (not typed_wait_matches(step, binding)
                        or projected.get("question_id") is not None
                        or projected.get("correlation_id") != binding["wait_correlation_id"]):
                    raise TaskLifecycleError("Original typed provider wait changed")
        else:
            revision = lifecycle_record.get("task_revision") or {}
            questions = [question for question in revision.get("unresolved", ())
                         if question.get("question_id") == binding["question_id"]]
            if (len(questions) != 1
                    or questions[0].get("verified_source_binding") != binding
                    or (questions[0].get("status") == "open"
                        and projected.get("question_id") != binding["question_id"])):
                raise TaskLifecycleError("Original provider wait binding changed")
        touched = db.execute(update(TenantSetting).where(
            TenantSetting.id == stored.id, TenantSetting.tenant_id == tenant_id,
            TenantSetting.setting_key == key, TenantSetting.setting_value == stored.setting_value,
        ).values(setting_value=TenantSetting.setting_value, updated_at=TenantSetting.updated_at))
        if touched.rowcount != 1 or (not replay_only and datetime.now(timezone.utc) >= expiry):
            raise TaskLifecycleError("Original provider wait binding changed")
        claim_observation(db, expected=observation, **arguments)

    if datetime.now(timezone.utc) >= expiry:
        # Only reconcile a previously committed receipt for this sealed event.
        # The expired path cannot enter settlement or dispatch.
        with sessions() as db:
            try:
                assignment_reply_proof(
                    db, identity, run_id, observation.setting_id,
                    claim=lambda session, row: claim_source(session, row, replay_only=True),
                )
            except (ObservationError, TaskLifecycleError):
                return {"status": "ignored", "reason": "reply_binding_expired"}
        return {"status": "already_applied", "run_id": run_id}

    scope = {"tenant_id": tenant_id, "workspace_id": identity["workspace_id"],
             "session_factory": sessions}
    runs = GoalRunService(**scope)
    lifecycle = TaskLifecycle(runs, GoalService(**scope))
    executor = AssignmentExecutor(lifecycle)
    run = runs.get_run(run_id)
    if run is None or type(run.get("material_revision")) is not int:
        return {"status": "ignored", "reason": "reply_wait_unavailable"}

    try:
        result = executor.record_external_response(
            run_id, binding["wait_correlation_id"], response=answer,
            source=binding.get("reply_source", document["source"]),
            evidence=observation.setting_id,
            reply_id=f"provider-observation:{observation.setting_id}",
            expected_wait_revision=run["material_revision"], source_claim=claim_source,
        )
    except TaskLifecycleConcurrencyError:
        raise
    except (AssignmentError, TaskLifecycleError):
        return {"status": "ignored", "reason": "reply_wait_changed"}
    if result.get("status") in ("resolved", "resumed") and not result.get("replayed"):
        # Settlement is durable before this await. Existing startup recovery
        # owns the original run if this worker is lost here.
        await executor.resume_from_verified_evidence(run_id)
    return {"status": result.get("status"), "run_id": run_id}


def assignment_reply_proof(db, identity, run_id, observation_id, *, claim=None):
    """Return a stable receipt digest from the exact scoped assignment row."""
    from core.assignment_launch_write_service import original_task_material_matches
    from core.assignment_plan import canonical_sha256

    run = db.query(GoalRun).filter_by(
        id=run_id, created_by=identity["user_id"], tenant_id=identity["tenant_id"],
        workspace_id=identity["workspace_id"],
    ).with_for_update().one_or_none()
    if run is None:
        raise ObservationError("SOURCE_ASSIGNMENT_REPLY_UNVERIFIED")
    params = run.parameters or {}
    if "original_assignment_launch" in params and not original_task_material_matches(run):
        raise ObservationError("SOURCE_ASSIGNMENT_REPLY_UNVERIFIED")
    assignment = (params.get("task_lifecycle") or {}).get("assignment") or {}
    receipts = [
        receipt for step in assignment.get("steps", ()) for receipt in step.get("reply_receipts", ())
        if receipt.get("reply_id") == f"provider-observation:{observation_id}"
        and receipt.get("identity_kind") == "explicit"
    ]
    if len(receipts) != 1 or receipts[0].get("outcome") != "resolved":
        raise ObservationError("SOURCE_ASSIGNMENT_REPLY_UNVERIFIED")
    if claim is not None:
        claim(db, run)
    return {"run_id": run_id, "observation_id": observation_id,
            "receipt_digest": canonical_sha256(receipts[0])}
