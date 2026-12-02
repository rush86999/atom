"""UserTask framing over the existing decision receipt/verification engine.

Validation and editable-field preparation remain in user_task_service, shared
with chat. This module owns only a clean API transaction and original receipt.
"""
from types import SimpleNamespace
import uuid

from sqlalchemy import Text, cast, delete, update
from sqlalchemy.exc import IntegrityError

from core import agent_decision_write_service as decisions
from core import user_task_service as tasks
from core.models import AuditEventType, AuditLog, UserRole, UserTask
from core.personal_scope import resolve_tenant_id

_SCALARS = ('id', 'tenant_id', 'user_id', 'project_id', 'title', 'description',
            'status', 'priority', 'due_date', 'estimated_hours', 'actual_hours', 'color')


def _snapshot(db, identity, actor):
    found = db.query(UserTask, cast(UserTask.tags, Text),
                     cast(UserTask.metadata_json, Text)).filter(
        UserTask.id == identity, UserTask.user_id == actor['id'],
        UserTask.tenant_id == actor['tenant_id']).populate_existing().first()
    if found is None:
        return None, None
    row, tags, metadata = found
    state = {key: getattr(row, key) for key in _SCALARS}
    state.update(raw_tags=tags, raw_metadata=metadata)
    return row, state


def _predicates(state):
    return [tasks._exact(getattr(UserTask, key), state[key]) for key in _SCALARS] + [
        tasks._exact(cast(UserTask.tags, Text), state['raw_tags']),
        tasks._exact(cast(UserTask.metadata_json, Text), state['raw_metadata'])]


def _claim_target(db, state, *, removing=False):
    statement = delete(UserTask) if removing else update(UserTask).values(
        updated_at=UserTask.updated_at)
    return db.execute(statement.where(*_predicates(state)).execution_options(
        synchronize_session=False)).rowcount == 1


def task_quote(serialized):
    """Exact browser-visible material; timestamps never stand in for content."""
    return {key: serialized.get(key) for key in (
        'id', 'title', 'description', 'dueDate', 'priority', 'status', 'project',
        'tags', 'estimatedHours', 'actualHours', 'color', 'metadata')}


def _actor_extra(actor):
    return {'actor_workspace_id': actor['raw_workspace_id'],
            'actor_tenant_id': actor['raw_tenant_id'],
            'actor_status': actor['status'], 'actor_role': actor['role']}


def _cancellation_expected(base, actor):
    extra = {**_actor_extra(actor), 'original_action': base['action'],
             'original_request_digest': base['request_digest']}
    material = {'operation_id': base['operation_id'], 'target_id': base['target_id'],
                'original_action': base['action'], 'request_digest': base['request_digest'],
                'authority': extra}
    return {**base, 'action': 'task_request_cancelled',
            'target_tenant_id': actor['tenant_id'], 'target_workspace_id': actor['workspace_id'],
            'agent_name': 'Task request cancellation', 'prior_status': 'not_recorded',
            'result_status': 'cancelled', 'prior_digest': decisions._state_digest({'original_slot': 'absent'}),
            'result_digest': decisions._state_digest(material), 'actor_role': actor['role'],
            'tenant_id': actor['tenant_id'], 'resource': 'task-request:' + base['target_id'],
            'extra': extra}


def write_task_operation(db, *, actor_user, payload, kind, serialize,
                         task_id=None, read_only=False, cancel_only=False):
    # Outside any rollback handler: the caller alone owns its pending work.
    tasks._require_task_transaction_ownership(db)
    actor = decisions._resolve_actor(
        db, SimpleNamespace(id=getattr(actor_user, 'id', actor_user)),
        minimum_role=UserRole.GUEST, authority_label='authenticated task writer')
    if not actor.get('ok'):
        return decisions._actor_refusal(actor)
    for field, actual in (('expected_actor_id', actor['id']),
                          ('expected_workspace_id', actor['workspace_id']),
                          ('expected_tenant_id', actor['tenant_id'])):
        if field in payload and payload[field] != actual:
            return decisions._refused('Original task scope differs from the current account',
                                      error_code='AUTHORITY_CHANGED')
    supplied = payload.get('operation_id')
    if supplied is not None and (not isinstance(supplied, str) or not supplied.strip()):
        return decisions._refused('operation_id must be a string', http_status=422,
                                  error_code='VALIDATION_ERROR')
    if (read_only or cancel_only) and not str(supplied or '').strip():
        return decisions._refused('Original operation_id is required', http_status=422,
                                  error_code='VALIDATION_ERROR')
    key = tasks._idempotency_key(payload) if kind == 'create' else None
    if supplied is None and key:
        supplied = tasks._material_digest({'actor': actor['id'], 'key': key})
    try:
        operation_id = decisions._operation_id('task-' + kind, supplied)
    except ValueError:
        return decisions._refused('operation_id is malformed', http_status=422,
                                  error_code='VALIDATION_ERROR')
    identity = ((tasks._idempotent_task_id(actor['id'], key) if key else
                 str(uuid.uuid5(uuid.NAMESPACE_URL, operation_id)))
                if kind == 'create' else str(task_id))
    action = 'task_' + kind
    request = {k: v for k, v in payload.items() if k != 'operation_id'}
    base = {'operation_id': operation_id, 'schema': decisions.REVIEW_SCHEMA,
            'action': action, 'event_type': AuditEventType.UPDATE.value,
            'target_id': identity, 'actor_id': actor['id'],
            'request_digest': decisions._request_digest(action, identity, request)}

    def authority(expected):
        return decisions._feedback_authority_matches(expected, actor)

    def resource(expected):
        return expected.get('resource') == 'task:' + identity

    def verified_data(expected):
        with decisions._fresh_session(db) as fresh:
            current = decisions._resolve_actor(fresh, SimpleNamespace(id=actor['id']),
                                               minimum_role=UserRole.GUEST)
            if not current.get('ok') or not decisions._feedback_authority_matches(expected, current):
                return None
            if kind == 'delete':
                if fresh.get(UserTask, identity) is not None:
                    return None
                state = {'id': identity, 'absent': True}
                data = {'deleted': identity}
            else:
                row, state = _snapshot(fresh, identity, actor)
                if state is None:
                    return None
                data = {'task': serialize(row)}
            if decisions._state_digest({'state': state, 'decision': expected['extra']}) != expected['result_digest']:
                return None
            return data

    def check(expected):
        return verified_data(expected) is not None

    def data(expected):
        return verified_data(expected) or {'task_id': identity}

    cancellation = _cancellation_expected(base, actor)

    def cancellation_verified():
        if decisions._verify_audit(db, cancellation)['status'] != 'verified':
            return False
        current = decisions._resolve_actor(db, SimpleNamespace(id=actor['id']),
                                           minimum_role=UserRole.GUEST)
        return bool(current.get('ok') and decisions._feedback_authority_matches(cancellation, current))

    def cancelled_result(replayed=False):
        return {'status': 'cancelled', 'http_status': 200 if read_only or cancel_only else 409,
                'operation_id': operation_id, 'audit_id': operation_id, 'task_id': identity,
                'cancelled': True, 'original_effect': 'none', 'original_kind': kind,
                'message': 'The pending request was discarded; no task change was made.',
                'verification': {'status': 'already_applied' if replayed else 'verified',
                                 'effect': 'committed', 'effect_scope': 'request_cancellation',
                                 'audit_id': operation_id}}

    def cancelled_receipt():
        try:
            with decisions._fresh_session(db) as fresh:
                row = fresh.get(AuditLog, operation_id)
                if row is None or row.action != 'task_request_cancelled':
                    return None
            # Recompute the expected keyed commitment from this exact request;
            # stored metadata alone never authorizes clearing an uncertain save.
            if cancellation_verified():
                return cancelled_result(True)
        except Exception as exc:
            decisions.logger.warning('Task cancellation receipt unavailable: operation_id=%s error_class=%s', operation_id, type(exc).__name__)
        return decisions._effect_unknown(operation_id, identity)

    def original_result():
        terminal = cancelled_receipt()
        if terminal is not None:
            return terminal
        return decisions._replay(db, operation_id, base, authority=actor,
            target_check=check, success_data=data, authority_check=authority, resource_check=resource)

    replay = original_result()
    if replay is not None:
        return replay
    if read_only:
        return decisions._effect_unknown(operation_id, identity)
    try:
        user = tasks.resolve_active_user(db, actor_user)
        if (str(user.role) != actor['role'] or user.tenant_id != actor['raw_tenant_id']
                or user.workspace_id != actor['raw_workspace_id']):
            db.rollback()
            return decisions._conflict('Task authority changed', code='AUTHORITY_CHANGED')
        tasks.claim_active_user(db, user)
        if db.get(AuditLog, operation_id) is not None:
            db.rollback()
            return original_result() or decisions._effect_unknown(operation_id, identity)
        if cancel_only:
            # The User claim serializes this slot against the original writer.
            # Existing committed originals were reconciled above. Do not infer
            # safe create cancellation if a target exists without its receipt.
            if kind == 'create' and db.get(UserTask, identity) is not None:
                db.rollback()
                return decisions._effect_unknown(operation_id, identity)
            expected = cancellation
            success = {'cancelled': True, 'original_effect': 'none'}
            audit = decisions._audit_row(expected=expected, actor=actor)
            audit.description = 'Original task request cancellation recorded'
        else:
            if kind == 'create':
                row, changed = tasks.prepare_user_task_create(db, user, payload, identity=identity)
                prior = {'absent': True}
                if not changed:
                    result = decisions._no_change({'task': serialize(row), 'operation_id': operation_id, 'audit_id': None}, 'The original task already exists')
                    db.rollback()
                    return result
            else:
                row, prior = _snapshot(db, identity, actor)
                if row is None:
                    db.rollback()
                    raise tasks.TaskNotFound('Task not found')
                if 'expected_task' in payload and payload['expected_task'] != task_quote(serialize(row)):
                    db.rollback()
                    return decisions._conflict('Task changed; refresh before editing', code='STALE_TARGET')
                if not _claim_target(db, prior, removing=kind == 'delete'):
                    db.rollback()
                    return decisions._conflict('Task changed; no write applied', code='STALE_TARGET')
                if kind == 'update':
                    tasks.prepare_user_task_update(db, user, row, payload)
                elif kind == 'delete':
                    db.expunge(row)
            db.flush()
            if kind == 'delete':
                state = {'id': identity, 'absent': True}
                success = {'deleted': identity}
            else:
                row, state = _snapshot(db, identity, actor)
                if state is None:
                    db.rollback()
                    return decisions._not_applied('Task scope changed; no write applied')
                success = {'task': serialize(row)}
                if kind == 'update' and state == prior:
                    db.rollback()
                    return decisions._no_change({**success, 'operation_id': operation_id, 'audit_id': None}, 'Task already has these values')
            extra = _actor_extra(actor)
            expected = {**base, 'target_tenant_id': actor['tenant_id'],
                        'target_workspace_id': actor['workspace_id'], 'agent_name': 'Task write',
                        'prior_status': 'absent' if kind == 'create' else 'present',
                        'result_status': 'absent' if kind == 'delete' else 'present',
                        'prior_digest': decisions._state_digest(prior),
                        'result_digest': decisions._state_digest({'state': state, 'decision': extra}),
                        'actor_role': actor['role'], 'tenant_id': actor['tenant_id'],
                        'resource': 'task:' + identity, 'extra': extra}
            audit = decisions._audit_row(expected=expected, actor=actor)
            audit.description = 'Task write recorded'
    except tasks.TaskAuthorityError:
        db.rollback()
        return decisions._conflict('Task authority changed; no task write applied', code='AUTHORITY_CHANGED')
    except tasks.TaskServiceError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        return decisions._replay(db, operation_id, base, authority=actor,
            target_check=check, success_data=data, authority_check=authority,
            resource_check=resource) or decisions._not_applied('Task preparation rolled back')
    except Exception:
        db.rollback()
        return decisions._not_applied('Task preparation could not be completed')
    if cancel_only:
        result = decisions._commit_and_verify(db, expected=expected, audit_row=audit,
            target_check=cancellation_verified, success_data=success, authority=actor,
            replay_check=lambda _expected: cancellation_verified(),
            replay_data=lambda _expected: success, authority_check=authority,
            resource_check=lambda value: value.get('resource') == cancellation['resource'])
        if result['status'] in ('verified', 'already_applied'):
            return cancelled_result(result['status'] == 'already_applied')
        if result['status'] == 'conflict':
            # A competing original receipt can win the PK. Reconcile that
            # actual result, never turn it into a cancellation or overwrite it.
            winner = original_result()
            if winner is not None:
                return winner
        result.setdefault('verification', {})['effect_scope'] = 'request_cancellation'
        return result
    return decisions._commit_and_verify(db, expected=expected, audit_row=audit,
        target_check=lambda: check(expected), success_data=success, authority=actor,
        replay_check=check, replay_data=data, authority_check=authority, resource_check=resource)
