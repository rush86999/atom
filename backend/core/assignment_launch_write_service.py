"""Original assignment admission using the existing sealed decision receipt.

TaskLifecycle remains the storage owner; AssignmentExecutor remains the only
work executor. A replay reads its original run and never dispatches again.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from core import agent_decision_write_service as decisions
from core.models import AuditEventType, AuditLog, GoalObjective, GoalRun, User, UserRole
from core.orm_transaction_ownership import caller_has_orm_writes


def _material(db, run_id, actor):
    row = db.query(GoalRun).filter(
        GoalRun.id == run_id, GoalRun.workspace_id == actor['workspace_id'],
        GoalRun.tenant_id == actor['tenant_id'], GoalRun.created_by == actor['id'],
    ).populate_existing().first()
    if row is None:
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
            or frame.get('assignment_id') != assignment.get('assignment_id')):
        return None
    return {'run_id': row.id, 'goal_id': row.goal_id, 'actor_id': row.created_by,
            'workspace_id': row.workspace_id, 'tenant_id': row.tenant_id, 'frame': frame}


async def admit_original_launch(db, *, actor_user, key, payload, prepare,
                                executor_factory, read_only=False):
    """Atomically stage goal/run/plan and receipt, or inspect the original.

    The original payload is captured before preparation can fill derived fields.
    Preparation uses existing source/planner policies; it never executes work.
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
            if not current.get('ok') or not decisions._feedback_authority_matches(expected, current):
                return None
            state = _material(fresh, run_id, current)
            if state is None or decisions._state_digest(
                    {'state': state, 'decision': expected['extra']}) != expected['result_digest']:
                return None
            frame = state['frame']
            return {'run_id': run_id, 'plan_revision': frame['plan_revision'],
                    'teaching_revision': frame['teaching_revision'],
                    'workspace_id': actor['workspace_id'], 'tenant_id': actor['tenant_id']}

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
        principal = db.query(User).filter(User.id == actor['id']).populate_existing().one()
        plan, _employee_id = await prepare(principal)
        if not decisions._claim_actor(db, actor):
            db.rollback()
            return finish(decisions._conflict('Assignment authority changed', code='AUTHORITY_CHANGED'))
        # A competitor may have committed while this writer waited for the actor.
        if db.get(AuditLog, operation_id) is not None:
            db.rollback()
            return finish(replay() or decisions._effect_unknown(operation_id, run_id))
        executor = executor_factory(actor)
        frame = {'operation_id': operation_id, 'request_digest': base['request_digest'],
                 'actor_id': actor['id'], 'plan_revision': plan.get('plan_revision'),
                 'teaching_revision': (plan.get('teaching_snapshot') or {}).get('revision')}
        conversation = payload.get('conversation_id') or 'assignment-launch-' + run_id
        executor.lifecycle.stage_assignment_creation(
            db, run_id=run_id, actor_id=actor['id'], conversation_id=conversation,
            objective_text=payload['objective'], assignment=plan, launch_frame=frame)
        extra = {'actor_workspace_id': actor['raw_workspace_id'],
                 'actor_tenant_id': actor['raw_tenant_id'], 'actor_status': actor['status'],
                 'actor_role': actor['role']}
        state = _material(db, run_id, actor)
        if state is None:
            raise ValueError('Staged assignment scope mismatch')
        expected = {**base, 'target_tenant_id': actor['tenant_id'],
                    'target_workspace_id': actor['workspace_id'], 'tenant_id': actor['tenant_id'],
                    'actor_role': actor['role'], 'agent_name': 'Assignment launch',
                    'prior_status': 'absent', 'result_status': 'present',
                    'prior_digest': decisions._state_digest(None),
                    'result_digest': decisions._state_digest({'state': state, 'decision': extra}),
                    'resource': 'assignment:' + run_id, 'extra': extra}
        audit = decisions._audit_row(expected=expected, actor=actor)
        audit.description = 'Original assignment admission recorded'
        success = {'run_id': run_id, 'plan_revision': frame['plan_revision'],
                   'teaching_revision': frame['teaching_revision'],
                    'workspace_id': actor['workspace_id'], 'tenant_id': actor['tenant_id']}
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
