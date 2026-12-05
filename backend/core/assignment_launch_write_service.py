"""Original assignment admission using the existing sealed decision receipt.

TaskLifecycle remains the storage owner; AssignmentExecutor remains the only
work executor. A replay reads its original run and never dispatches again.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from core import agent_decision_write_service as decisions
from core.models import AuditEventType, AuditLog, GoalObjective, GoalRun, User, UserRole
from core.orm_transaction_ownership import caller_has_orm_writes


def _initial_task_digest(run_id, frame, lifecycle):
    return decisions._state_digest({'phase': 'initial_assignment', 'run_id': run_id,
        'operation_id': frame['operation_id'], 'lifecycle': lifecycle})


def original_task_material_matches(row):
    """Verify initial material or a successor sealed by the existing lifecycle CAS.

    This is an integrity check only. Current-authority checks remain with the
    receipt reader/executor and public mutation routes.
    """
    try:
        params = row.parameters
        frame = params['original_assignment_launch']
        lifecycle = params['task_lifecycle']
        version = lifecycle['task_version']
        if type(version) is not int or version < 1:
            return False
        if version == 1:
            return ('original_assignment_progress' not in params
                and frame.get('initial_material_digest') == _initial_task_digest(row.id, frame, lifecycle))
        return params.get('original_assignment_progress') == original_task_progress_seal(
            row.id, frame, lifecycle)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def original_task_progress_seal(run_id, frame, lifecycle):
    """Keyed commitment for a normal lifecycle successor; no new storage owner."""
    if not isinstance(frame.get('initial_material_digest'), str):
        raise ValueError('Original task material is unavailable')
    return decisions._state_digest({'phase': 'assignment_progress', 'run_id': run_id,
        'operation_id': frame['operation_id'],
        'initial_material_digest': frame['initial_material_digest'], 'lifecycle': lifecycle})


def _material(db, run_id, actor):
    row = db.query(GoalRun).filter(
        GoalRun.id == run_id, GoalRun.workspace_id == actor['workspace_id'],
        GoalRun.tenant_id == actor['tenant_id'], GoalRun.created_by == actor['id'],
    ).populate_existing().first()
    if row is None or not original_task_material_matches(row):
        return None
    goal = db.query(GoalObjective).filter(
        GoalObjective.id == row.goal_id,
        GoalObjective.workspace_id == actor['workspace_id'],
        GoalObjective.tenant_id == actor['tenant_id'],
        GoalObjective.owner_id == actor['id'],
    ).first()
    parameters = row.parameters or {}
    frame = parameters.get('original_assignment_launch')
    assignment = (parameters.get('task_lifecycle') or {}).get('assignment') or {}
    if (goal is None or not isinstance(frame, dict)
            or frame.get('goal_id') != row.goal_id
            or frame.get('assignment_id') != assignment.get('assignment_id')
            or assignment.get('workspace_id') != actor['workspace_id']
            or assignment.get('tenant_id') != actor['tenant_id']):
        return None
    return {'run_id': row.id, 'goal_id': row.goal_id, 'actor_id': row.created_by,
            'workspace_id': row.workspace_id, 'tenant_id': row.tenant_id, 'frame': frame}


def _cancelled_material(db, run_id, actor, request_digest):
    goal_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "assignment-goal:" + run_id))
    if db.get(GoalRun, run_id) is not None or db.get(GoalObjective, goal_id) is not None:
        return None
    return {'run_id': run_id, 'actor_id': actor['id'],
            'workspace_id': actor['workspace_id'], 'tenant_id': actor['tenant_id'],
            'request_digest': request_digest, 'original_request_cancelled': True}


def current_launch_scope(db, actor_user):
    actor = decisions._resolve_actor(db, actor_user, minimum_role=UserRole.GUEST,
                                     authority_label='authenticated assignment reader')
    if not actor.get('ok'):
        refusal = decisions._actor_refusal(actor)
        raise HTTPException(status_code=int(refusal.get('http_status') or 403), detail=refusal)
    return {'actor_id': actor['id'], 'workspace_id': actor['workspace_id'],
            'tenant_id': actor['tenant_id']}


def _original_source_link_matches(db, run_id, actor, extra):
    if "source_link" not in extra:
        return True
    from core.invoice_launch_attachment import verify_invoice_assignment_link

    return verify_invoice_assignment_link(db, run_id, actor, extra["source_link"])


def original_launch_allows_execution(run_id, session_factory, *, source_execution_id=None):
    """Fresh admission proof for the ordinary executor and startup recovery.

    Failure is a hold, never a repair, replacement task or automatic retry.
    This verifies admission, not the outcome of any external work.
    """
    try:
        with session_factory() as db:
            run = db.get(GoalRun, run_id)
            if run is None:
                return False
            frame = (run.parameters or {}).get('original_assignment_launch')
            if not isinstance(frame, dict):
                return False
            operation_id = frame.get('operation_id')
            if not isinstance(operation_id, str):
                return False
            row = db.get(AuditLog, operation_id)
            if row is None:
                return False
            metadata = json.loads(row.metadata_json or '{}')
            if not isinstance(metadata, dict):
                return False
            actor = decisions._resolve_actor(
                db, SimpleNamespace(id=run.created_by), minimum_role=UserRole.GUEST,
                authority_label='original assignment execution')
            if not actor.get('ok'):
                return False
            expected = decisions._expected_from_metadata(metadata, operation_id=operation_id)
            if (metadata.get('schema') != decisions.REVIEW_SCHEMA
                    or metadata.get('action') != 'assignment_launch'
                    or metadata.get('target_id') != run_id
                    or metadata.get('actor_id') != actor['id']
                    or metadata.get('target_workspace_id') != actor['workspace_id']
                    or metadata.get('target_tenant_id') != actor['tenant_id']
                    or metadata.get('tenant_id') != actor['tenant_id']
                    or metadata.get('resource') != 'assignment:' + run_id
                    or metadata.get('request_digest') != frame.get('request_digest')
                    or not decisions._feedback_authority_matches(expected, actor)):
                return False
            if source_execution_id is not None:
                source = expected["extra"].get("source_link")
                if not isinstance(source, dict) or source.get("execution_id") != source_execution_id:
                    return False
            state = _material(db, run_id, actor)
            return (state is not None
                    and _original_source_link_matches(db, run_id, actor, expected['extra'])
                    and decisions._state_digest({'state': state, 'decision': expected['extra']})
                    == expected['result_digest']
                    and decisions._verify_audit(db, expected).get('status') == 'verified')
    except Exception:
        return False


async def admit_original_launch(db, *, actor_user, key, payload, prepare,
                                executor_factory, read_only=False, cancel_only=False, expected_scope=None,
                                stage_source_link=None):
    """Atomically stage goal/run/plan and receipt, or inspect the original.

    The original payload is captured before preparation can fill derived fields.
    Preparation uses existing source/planner policies. A model-backed caller
    must separately admit and retain its proposal dispatch before invoking it;
    this transaction owns task admission, not exactly-once provider execution.
    """
    if decisions.caller_work_pending(db) or caller_has_orm_writes(db):
        return decisions._not_applied('Finish caller-owned work before starting an assignment')
    if not isinstance(key, str) or not key or len(key) > 180:
        return decisions._refused('idempotency_key must be a nonempty string of at most 180 characters',
                                  http_status=422, error_code='VALIDATION_ERROR')
    subject_id = str(getattr(actor_user, 'id', '') or '')
    operation_id = 'assignment-launch:' + str(uuid.uuid5(
        uuid.NAMESPACE_URL, decisions._canonical([subject_id, key])))
    run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, operation_id))

    def finish(outcome):
        if outcome.get('status') in ('verified', 'already_applied'):
            return outcome
        outcome = {**outcome, 'operation_id': operation_id, 'target_id': run_id}
        return decisions.retain_original_refusal(
            db, outcome, operation_id=operation_id, actor_id=subject_id)

    actor = decisions._resolve_actor(db, actor_user, minimum_role=UserRole.GUEST,
                                     authority_label='authenticated assignment writer')
    if not actor.get('ok'):
        return finish(decisions._actor_refusal(actor))
    if expected_scope is not None:
        fields = {'actor_id', 'workspace_id', 'tenant_id'}
        if (not isinstance(expected_scope, dict) or set(expected_scope) != fields
                or not all(isinstance(expected_scope[x], str) and expected_scope[x] for x in fields)):
            return finish(decisions._refused('Original assignment scope is malformed',
                http_status=422, error_code='VALIDATION_ERROR'))
        if any(expected_scope[name] != actor['id' if name == 'actor_id' else name] for name in fields):
            return finish(decisions._refused('Original assignment scope changed',
                http_status=403, error_code='AUTHORITY_CHANGED'))
    action = 'assignment_launch'
    base = {'operation_id': operation_id, 'schema': decisions.REVIEW_SCHEMA,
            'action': action, 'event_type': AuditEventType.UPDATE.value,
            'target_id': run_id, 'actor_id': actor['id'],
            'request_digest': decisions._request_digest(action, run_id, payload)}

    def authority(expected):
        return decisions._feedback_authority_matches(expected, actor)

    def resource(metadata):
        return metadata.get('resource') == 'assignment:' + run_id

    def verified_data(expected):
        with decisions._fresh_session(db) as fresh:
            current = decisions._resolve_actor(
                fresh, SimpleNamespace(id=actor['id']), minimum_role=UserRole.GUEST,
                authority_label='original assignment reader')
            if (not current.get('ok') or not decisions._feedback_authority_matches(expected, current)
                    or expected.get('target_workspace_id') != current['workspace_id']
                    or expected.get('target_tenant_id') != current['tenant_id']):
                return None
            cancelled = expected.get('result_status') == 'cancelled'
            if expected.get('result_status') not in ('present', 'cancelled'):
                return None
            if cancelled != (expected['extra'].get('original_request_cancelled') is True):
                return None
            state = (_cancelled_material(fresh, run_id, current, base['request_digest'])
                     if cancelled else _material(fresh, run_id, current))
            if state is None or decisions._state_digest(
                    {'state': state, 'decision': expected['extra']}) != expected['result_digest']:
                return None
            if not cancelled and not _original_source_link_matches(
                    fresh, run_id, current, expected['extra']):
                return None
            common = {'run_id': run_id, 'actor_id': actor['id'],
                      'workspace_id': actor['workspace_id'], 'tenant_id': actor['tenant_id']}
            if cancelled:
                return {**common, 'cancelled': True, 'original_effect': 'none'}
            frame = state['frame']
            return {**common, 'plan_revision': frame['plan_revision'],
                    'teaching_revision': frame['teaching_revision']}

    def check(expected):
        return verified_data(expected) is not None

    def data(expected):
        value = verified_data(expected)
        if value is None:
            raise ValueError('Original assignment admission is unavailable')
        return value

    def replay():
        return decisions._replay(
            db, operation_id, base, authority=actor, target_check=check,
            success_data=data, authority_check=authority, resource_check=resource)

    original = replay()
    if original is not None:
        return finish(original)
    if read_only:
        return decisions._effect_unknown(operation_id, run_id)
    try:
        plan = None
        if not cancel_only:
            principal = db.query(User).filter(User.id == actor['id']).populate_existing().one()
            plan, _employee_id = await prepare(principal)
            if (plan.get('workspace_id') != actor['workspace_id']
                    or plan.get('tenant_id') != actor['tenant_id']):
                db.rollback()
                return finish(decisions._conflict('Assignment preparation scope changed', code='AUTHORITY_CHANGED'))
        if not decisions._claim_actor(db, actor):
            db.rollback()
            return finish(decisions._conflict('Assignment authority changed', code='AUTHORITY_CHANGED'))
        # Admission and cancellation contend for the SAME original receipt.
        if db.get(AuditLog, operation_id) is not None:
            db.rollback()
            return finish(replay() or decisions._effect_unknown(operation_id, run_id))
        if _cancelled_material(db, run_id, actor, base['request_digest']) is None:
            db.rollback()
            return decisions._effect_unknown(operation_id, run_id)
        extra = {'actor_workspace_id': actor['raw_workspace_id'],
                 'actor_tenant_id': actor['raw_tenant_id'], 'actor_status': actor['status'],
                 'actor_role': actor['role']}
        common = {'run_id': run_id, 'actor_id': actor['id'],
                  'workspace_id': actor['workspace_id'], 'tenant_id': actor['tenant_id']}
        if cancel_only:
            extra['original_request_cancelled'] = True
            state = _cancelled_material(db, run_id, actor, base['request_digest'])
            success = {**common, 'cancelled': True, 'original_effect': 'none'}
        else:
            executor = executor_factory(actor)
            if plan.get('initial_questions') and not plan.get('steps'):
                # Same existing idle ledger, staged with the question and
                # receipt so a lost post-commit response cannot lose the wait.
                plan = executor._open_idle(plan, reason='waiting for initial information')
                plan['status'] = 'blocked'
            frame = {'operation_id': operation_id, 'request_digest': base['request_digest'],
                     'actor_id': actor['id'], 'plan_revision': plan.get('plan_revision'),
                     'teaching_revision': (plan.get('teaching_snapshot') or {}).get('revision')}
            conversation = payload.get('conversation_id') or 'assignment-launch-' + run_id
            staged = executor.lifecycle.stage_assignment_creation(
                db, run_id=run_id, actor_id=actor['id'], conversation_id=conversation,
                objective_text=payload['objective'], assignment=plan, launch_frame=frame)
            parameters = dict(staged.parameters)
            sealed_frame = dict(parameters['original_assignment_launch'])
            sealed_frame['initial_material_digest'] = _initial_task_digest(
                run_id, sealed_frame, parameters['task_lifecycle'])
            parameters['original_assignment_launch'] = sealed_frame
            staged.parameters = parameters
            if stage_source_link is not None:
                extra["source_link"] = stage_source_link(run_id)
            # Production sessions disable autoflush. Persist the sealed frame
            # in this transaction before _material refreshes the run.
            db.flush()
            state = _material(db, run_id, actor)
            success = {**common, 'plan_revision': frame['plan_revision'],
                       'teaching_revision': frame['teaching_revision']}
        if state is None:
            raise ValueError('Staged assignment scope mismatch')
        expected = {**base, 'target_tenant_id': actor['tenant_id'],
                    'target_workspace_id': actor['workspace_id'], 'tenant_id': actor['tenant_id'],
                    'actor_role': actor['role'], 'agent_name': 'Assignment launch',
                    'prior_status': 'absent', 'result_status': 'cancelled' if cancel_only else 'present',
                    'prior_digest': decisions._state_digest(None),
                    'result_digest': decisions._state_digest({'state': state, 'decision': extra}),
                    'resource': 'assignment:' + run_id, 'extra': extra}
        audit = decisions._audit_row(expected=expected, actor=actor)
        audit.description = 'Original assignment request cancellation recorded' if cancel_only else 'Original assignment admission recorded'
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        return finish(replay() or decisions._not_applied('Assignment preparation rolled back'))
    except Exception:
        db.rollback()
        return finish(decisions._not_applied('Assignment preparation could not be completed'))
    return finish(decisions._commit_and_verify(
        db, expected=expected, audit_row=audit, target_check=lambda: check(expected),
        success_data=success, authority=actor, replay_check=check, replay_data=data,
        authority_check=authority, resource_check=resource))
