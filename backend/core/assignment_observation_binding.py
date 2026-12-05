"""Bind a verified provider enrollment to one original assignment question."""

from datetime import datetime, timezone
import hashlib
import json
import secrets
import uuid

from core import workflow_event_source_registration as registrations
from core.connection_service import ConnectionService
from core.models import GoalRun, TenantSetting
from core.task_lifecycle import TaskLifecycleError

_PREFIX = "assignment_observation_wait:"


def observation_enrollment_digest(document):
    """Bind the mailbox lineage while allowing its lease and cursor to advance."""
    return registrations._digest({name: document.get(name) for name in (
        "identity", "connection_id", "source", "operation_id", "request_digest",
        "provider_binding", "source_options", "event_observation_version",
    )})


def typed_reply_step(assignment, step_id):
    steps = [
        step for step in (assignment or {}).get("steps") or []
        if step.get("step_id") == step_id and step.get("adapter") == "assignment.wait"
    ]
    return steps[0] if len(steps) == 1 else None


def typed_wait_matches(step, binding):
    waiting = (step or {}).get("waiting") or {}
    return (
        bool(step) and step.get("status") == "waiting"
        and waiting.get("typed_binding") is True
        and waiting.get("correlation_id") == binding.get("wait_correlation_id")
        and registrations._digest(waiting) == binding.get("wait_digest")
    )


def bind_question_source(
    lifecycle, run_id, question_id, *, actor_id, connection_id, registration_id,
    event_type, expected_sender, expires_at, expected_task_version, answer_kind="text",
    recover_only=False,
):
    """Issue an opaque correlation for the owner's existing open question."""
    try:
        expiry = datetime.fromisoformat(expires_at)
    except (TypeError, ValueError) as exc:
        raise TaskLifecycleError("A timezone-aware source deadline is required") from exc
    now = datetime.now(timezone.utc)
    if expiry.tzinfo is None or expiry <= now:
        raise TaskLifecycleError("The source deadline must be in the future")
    sender = expected_sender.strip().casefold() if isinstance(expected_sender, str) else ""
    if not sender or len(sender) > 254 or "@" not in sender:
        raise TaskLifecycleError("An exact expected sender is required")
    if answer_kind not in ("text", "number", "boolean"):
        raise TaskLifecycleError("An exact answer kind is required")
    if type(expected_task_version) is not int or expected_task_version < 1:
        raise TaskLifecycleError("The current task version is required")

    scope = {
        "tenant_id": lifecycle.runs.tenant_id,
        "workspace_id": lifecycle.runs.workspace_id,
        "user_id": actor_id,
    }
    original = lifecycle.runs.get_run(run_id)
    if (original is None or original.get("created_by") != actor_id
            or original.get("status") != "waiting"
            or type(original.get("material_revision")) is not int):
        raise TaskLifecycleError("The original assignment is no longer waiting")
    sessions = lifecycle.runs._sessions()
    document = registrations.read_delivery_registration(
        connection_id, registration_id, db_factory=sessions,
    )
    if (document.get("identity") != scope
            or document.get("phase") != "registered"
            or document.get("enabled") is not True
            or type(document.get("event_observation_version")) is not int
            or document["event_observation_version"] != 1
            or event_type not in (document.get("event_types") or ())):
        raise TaskLifecycleError("The selected source is unavailable for this assignment")
    requested = {
        "scope": scope,
        "run_id": run_id,
        "question_id": question_id,
        "connection_id": connection_id,
        "registration_id": registration_id,
        "registration_digest": observation_enrollment_digest(document),
        "event_type": event_type,
        "expected_sender": sender,
        "answer_kind": answer_kind,
        "setup_task_version": expected_task_version,
        "expires_at": expiry.astimezone(timezone.utc).isoformat(),
    }

    direct = typed_reply_step(
        (lifecycle.get_task(run_id) or {}).get("assignment"), question_id)
    if direct is not None:
        waiting = direct.get("waiting") or {}
        party = str(waiting.get("party") or "").strip().casefold()
        channel = str(document["source"]).strip().casefold()
        expected_kind = {
            "price": "number", "amount": "number", "quantity": "number",
            "confirmation": "boolean", "eligibility": "boolean",
        }.get(waiting.get("expected_answer_type"), "text")
        if (party not in (sender, channel) or answer_kind != expected_kind
                or not waiting.get("correlation_id")):
            raise TaskLifecycleError("Source or answer kind does not match the typed wait")
        requested.update(
            step_id=question_id, wait_correlation_id=waiting["correlation_id"],
            wait_digest=registrations._digest(waiting),
            reply_source=sender if party == sender else document["source"],
        )

    def claim_authority(db):
        actor, identity, connection = registrations._authority(
            db, actor_id, connection_id, document["source"], require_manage=False,
        )
        if identity != scope:
            raise TaskLifecycleError("The source owner changed before binding")
        registrations._claim(db, actor, connection)
        registrations.claim_delivery_registration(db, document)

    def validate_wait(run, binding):
        projected = (run.waiting_on or {}).get("assignment_wait") or {}
        projected_question = None if direct is not None else question_id
        if (projected.get("question_id") != projected_question
                or projected.get("correlation_id") != binding["wait_correlation_id"]):
            raise TaskLifecycleError("The original question wait changed before binding")

    def recover():
        with sessions() as db:
            run = db.query(GoalRun).filter_by(
                id=run_id, tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"],
                created_by=actor_id, status="waiting",
            ).with_for_update().one_or_none()
            if run is None:
                raise TaskLifecycleError("The original assignment is no longer waiting")
            stored = (run.parameters or {}).get("task_lifecycle", {})
            if direct is not None:
                target = typed_reply_step(stored.get("assignment"), question_id)
                if not typed_wait_matches(target, requested):
                    raise TaskLifecycleError("The typed wait changed before binding")
            else:
                revision = stored.get("task_revision") or {}
                questions = [item for item in revision.get("unresolved", ())
                             if item.get("question_id") == question_id and item.get("status") == "open"]
                if len(questions) != 1:
                    raise TaskLifecycleError("The original assignment question is no longer open")
                target = questions[0]
            binding = target.get("verified_source_binding")
            if binding is None:
                return None
            if any(binding.get(key) != value for key, value in requested.items()):
                raise TaskLifecycleError("The original question already has a different source binding")
            validate_wait(run, binding)
            claim_authority(db)
            row = db.query(TenantSetting).filter_by(
                id=binding["binding_id"], tenant_id=scope["tenant_id"], setting_key=binding["key"],
            ).with_for_update().one_or_none()
            try:
                index = json.loads(row.setting_value) if row else {}
                token = ConnectionService()._decrypt(index["token_ciphertext"])["token"]
                key = _PREFIX + hashlib.sha256(token.encode("ascii")).hexdigest()
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise TaskLifecycleError("Source binding recovery is unavailable") from exc
            if index.get("binding") != binding or key != binding["key"]:
                raise TaskLifecycleError("Source binding recovery is unavailable")
            return {"correlation_token": token, "expires_at": binding["expires_at"]}

    previous = recover()
    if previous is not None:
        return previous

    if recover_only:
        raise TaskLifecycleError("Source binding recovery is unavailable")

    token = secrets.token_urlsafe(24)
    token_key = _PREFIX + hashlib.sha256(token.encode("ascii")).hexdigest()
    binding = dict(requested, binding_id=str(uuid.uuid4()), key=token_key, bound_at=now.isoformat())
    ciphertext = ConnectionService()._encrypt({"token": token})

    def stage(db, run):
        if (run.created_by != actor_id or run.tenant_id != scope["tenant_id"]
                or run.workspace_id != scope["workspace_id"] or run.status != "waiting"):
            raise TaskLifecycleError("The original assignment is no longer waiting")
        validate_wait(run, binding)
        claim_authority(db)
        db.add(TenantSetting(
            id=binding["binding_id"], tenant_id=scope["tenant_id"],
            setting_key=token_key, setting_value=json.dumps({"binding": binding, "token_ciphertext": ciphertext}, sort_keys=True),
        ))

    if direct is None:
        lifecycle.bind_question_observation(
            run_id, question_id, binding=binding, expected_task_version=expected_task_version,
            expected_wait_revision=original["material_revision"], before_commit=stage,
        )
    else:
        def bind_step(record, assignment):
            step = typed_reply_step(assignment, question_id)
            if (record.get("task_version") != expected_task_version
                    or (record.get("task_revision") or {}).get("authorization") == "cancelled"
                    or not typed_wait_matches(step, binding)
                    or step.get("verified_source_binding")):
                raise TaskLifecycleError("The typed wait changed before binding")
            step["verified_source_binding"] = dict(binding)
            return assignment, None

        lifecycle.mutate_assignment_and_task(
            run_id, bind_step, rationale="bind verified source to typed wait",
            expected_wait_revision=original["material_revision"], before_commit=stage,
        )
    result = recover()
    if result is None:
        raise TaskLifecycleError("Source binding recovery is unavailable")
    return result


def recover_question_source(lifecycle, run_id, question_id, *, actor_id):
    """Recover a saved marker without passing binding proof through the browser."""
    task = lifecycle.get_task(run_id) or {}
    questions = (task.get("task_revision") or {}).get("unresolved") or []
    binding = next((item.get("verified_source_binding") for item in questions
                    if item.get("question_id") == question_id and item.get("status") == "open"), None)
    if binding is None:
        step = typed_reply_step(task.get("assignment"), question_id)
        binding = (step or {}).get("verified_source_binding")
    if not isinstance(binding, dict) or type(binding.get("setup_task_version")) is not int:
        raise TaskLifecycleError("Source binding recovery is unavailable")
    result = bind_question_source(
        lifecycle, run_id, question_id, actor_id=actor_id,
        connection_id=binding["connection_id"], registration_id=binding["registration_id"],
        event_type=binding["event_type"], expected_sender=binding["expected_sender"],
        expires_at=binding["expires_at"], expected_task_version=binding["setup_task_version"],
        answer_kind=binding["answer_kind"], recover_only=True,
    )
    return {**result, "answer_kind": binding["answer_kind"]}
