"""Original employee proposal over the existing durable operation ledger.

This is a preparation adapter, not a task runner. A dispatching/unknown proposal
is never automatically repeated. Task creation and execution retain their owners.
"""
from types import SimpleNamespace
import copy
import hmac
import json
import uuid

from fastapi import HTTPException
from sqlalchemy import update, cast, Text
from sqlalchemy.exc import IntegrityError

from core import agent_decision_write_service as decisions
from core import outbound_operation_claim as operations
from core.models import AuditEventType, AuditLog, TaskOperationRecord, User, UserRole

KIND = 'generic:agent:employee_original_preparation'
DISPATCH_ACTION = 'employee_original_preparation_dispatch'


def _unverified(operation_id):
    raise HTTPException(503, detail={
        'error_code': 'EMPLOYEE_PREPARATION_UNVERIFIED',
        'operation_id': operation_id, 'replay': 'do_not_repeat',
        'message': 'The original employee preparation is in progress or unverified. Retain the original request.',
    })


def _authority(actor):
    return {k: actor[k] for k in ('id', 'role', 'status', 'raw_workspace_id', 'raw_tenant_id')}


def _matches(row, operation_id, actor, digest):
    return (row is not None and row.operation_id == operation_id
        and row.idempotency_key == operation_id and row.run_id == operation_id
        and row.operation_type == KIND and row.workspace_id == actor['workspace_id']
        and row.tenant_id == actor['tenant_id'] and row.payload_sha256 == digest)


def _dispatch_id(operation_id):
    return 'employee-proposal:' + str(uuid.uuid5(uuid.NAMESPACE_URL, operation_id))


def _identity(row):
    return {k: getattr(row, k) for k in ('id', 'workspace_id', 'tenant_id',
        'run_id', 'idempotency_key', 'payload_sha256', 'operation_id', 'operation_type')}


def _dispatch_matches(db, row, actor, digest):
    try:
        receipt_id = _dispatch_id(row.operation_id)
        audit = db.get(AuditLog, receipt_id)
        if audit is None or audit.action != DISPATCH_ACTION:
            return False
        metadata = json.loads(audit.metadata_json or '{}')
        seal = metadata.get('receipt_seal')
        if not isinstance(seal, str) or not hmac.compare_digest(
                seal, decisions._feedback_receipt_seal(audit, metadata)):
            return False
        expected = decisions._expected_from_metadata(metadata, operation_id=receipt_id)
        if (metadata.get('operation_id') != receipt_id
                or expected['action'] != DISPATCH_ACTION
                or expected['actor_id'] != actor['id']
                or expected['target_id'] != row.operation_id
                or expected['request_digest'] != digest
                or expected['target_workspace_id'] != actor['workspace_id']
                or expected['target_tenant_id'] != actor['tenant_id']
                or expected['result_status'] != 'dispatch_admitted'
                or not decisions._feedback_authority_matches(expected, actor)):
            return False
        return (expected['extra'].get('ledger') == _identity(row)
            and expected['result_digest'] == decisions._state_digest({
                'state': _identity(row), 'decision': expected['extra']}))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _record_dispatch(db, record_id, actor, digest):
    row = db.get(TaskOperationRecord, record_id)
    extra = {'actor_workspace_id': actor['raw_workspace_id'],
        'actor_tenant_id': actor['raw_tenant_id'], 'actor_status': actor['status'],
        'actor_role': actor['role'], 'ledger': _identity(row)}
    expected = {'operation_id': _dispatch_id(row.operation_id),
        'schema': decisions.REVIEW_SCHEMA, 'action': DISPATCH_ACTION,
        'event_type': AuditEventType.UPDATE.value, 'target_id': row.operation_id,
        'actor_id': actor['id'], 'request_digest': digest,
        'target_workspace_id': actor['workspace_id'], 'target_tenant_id': actor['tenant_id'],
        'tenant_id': actor['tenant_id'], 'actor_role': actor['role'],
        'agent_name': 'Employee preparation', 'prior_status': 'claimed',
        'result_status': 'dispatch_admitted', 'prior_digest': decisions._state_digest(None),
        'result_digest': decisions._state_digest({'state': _identity(row), 'decision': extra}),
        'resource': 'employee-preparation:' + row.operation_id, 'extra': extra}
    audit = decisions._audit_row(expected=expected, actor=actor)
    db.add(audit)


async def prepare_original(db, *, principal, operation_id, payload, prepare):
    """Reserve and claim before the first proposal; persist its exact local result.

    A receipt replay never reaches this adapter. Only a still-uncreated task may
    recover a sealed completed preparation; an in-flight generation cannot retry.
    All sessions here are independently owned; the caller session is untouched.
    """
    if operations.strict_json_roundtrip(payload) is None:
        raise HTTPException(422, detail='Original employee request must be finite JSON material')
    factory = lambda: decisions._fresh_session(db)
    with factory() as fresh:
        actor = decisions._resolve_actor(fresh, SimpleNamespace(id=principal.id),
            minimum_role=UserRole.GUEST, authority_label='original employee preparation')
        if not actor.get('ok'):
            raise HTTPException(int(actor.get('http_status') or 403), detail='Current employee preparation authority refused')
    operation_id = operation_id + ':proposal'
    digest = decisions._state_digest({'operation_id': operation_id,
        'actor': _authority(actor), 'request': payload})
    # Look up the stable actor/key identity globally before workspace allocation;
    # reassignment must not create another original in a new workspace.
    with factory() as fresh:
        row = fresh.query(TaskOperationRecord).filter(
            TaskOperationRecord.operation_id == operation_id).first()
        if row is None:
            if not decisions._claim_actor(fresh, actor):
                _unverified(operation_id)
            operations.allocate_generic_operation_record(fresh,
                workspace_id=actor['workspace_id'], tenant_id=actor['tenant_id'],
                operation_id=operation_id, action='employee_original_preparation',
                payload_hash=digest, scope_id=operation_id, operation_type=KIND)
            try:
                fresh.commit()
            except IntegrityError:
                fresh.rollback()
            row = fresh.query(TaskOperationRecord).filter(
                TaskOperationRecord.operation_id == operation_id).first()
        if not _matches(row, operation_id, actor, digest):
            raise HTTPException(409, detail={
                'error_code': 'ORIGINAL_EMPLOYEE_PREPARATION_CHANGED',
                'operation_id': operation_id, 'replay': 'do_not_repeat'})
        record_id, status = row.id, row.status
        result = copy.deepcopy(row.result_json)
        dispatch_exists = fresh.get(AuditLog, _dispatch_id(operation_id)) is not None
        if status == operations.SUCCEEDED and not _dispatch_matches(fresh, row, actor, digest):
            _unverified(operation_id)
    if status == operations.SUCCEEDED:
        return _read_result(result, operation_id, digest)
    if dispatch_exists:
        # The immutable dispatch admission outlives a reset/replaced ledger status.
        _unverified(operation_id)
    if status != operations.CLAIMED:
        _unverified(operation_id)

    def admission(session):
        if not decisions._claim_actor(session, actor):
            raise ValueError('original preparation authority changed')
        snapshot = session.query(TaskOperationRecord,
            cast(TaskOperationRecord.result_json, Text)).filter(
                TaskOperationRecord.id == record_id).populate_existing().first()
        if snapshot is None:
            raise ValueError('original preparation missing')
        row, raw_result = snapshot
        if not _matches(row, operation_id, actor, digest) or row.result_json is not None:
            raise ValueError('original preparation material changed')
        if row.status == operations.CLAIMED:
            if session.get(AuditLog, _dispatch_id(operation_id)) is not None:
                raise ValueError('original proposal already admitted')
        elif not _dispatch_matches(session, row, actor, digest):
            raise ValueError('original proposal dispatch proof unavailable')
        fields = ('id', 'workspace_id', 'tenant_id', 'run_id', 'idempotency_key',
                  'payload_sha256', 'operation_id', 'operation_type', 'status')
        predicates = [getattr(TaskOperationRecord, k) == getattr(row, k) for k in fields]
        predicates.append(TaskOperationRecord.result_json.is_(None) if raw_result is None
            else cast(TaskOperationRecord.result_json, Text) == raw_result)
        claimed = session.execute(update(TaskOperationRecord).where(*predicates)
            .values(status=TaskOperationRecord.status).execution_options(synchronize_session=False))
        if claimed.rowcount != 1:
            raise ValueError('original preparation claim lost')

    if not operations.mark_status(record_id, operations.DISPATCHING,
            expected_status=operations.CLAIMED, expected_payload_sha256=digest,
            db_factory=factory, transition_admission=admission,
            transition_effect=lambda session: _record_dispatch(session, record_id, actor, digest)):
        _unverified(operation_id)
    # No model/compile work precedes the winning durable dispatch admission.
    warm_llm = None
    try:
        # The route's ORM principal may predate dispatch admission. Pass a
        # fresh full User snapshot matching the authority actually claimed,
        # without refreshing/flushing/committing the caller's session.
        with factory() as fresh:
            current = fresh.get(User, actor['id'])
            if (current is None or not bool(current.is_active)
                    or str(current.role or '') != actor['role']
                    or str(current.status or '') != actor['status']
                    or current.workspace_id != actor['raw_workspace_id']
                    or current.tenant_id != actor['raw_tenant_id']):
                _unverified(operation_id)
            fresh.expunge(current)
        prepared = await prepare(current)
        warm_llm = prepared.get('llm')
        saved = {k: copy.deepcopy(prepared[k]) for k in (
            'plan', 'employee_id', 'proposal', 'proposal_result',
            'clarification', 'provider_model')}
        if saved['provider_model'] is not None:
            saved['provider_model'] = list(saved['provider_model'])
        result = {'outcome': 'prepared', 'prepared': saved}
    except HTTPException as exc:
        result = {'outcome': 'refused', 'http_status': exc.status_code,
                  'detail': exc.detail}
    except Exception:
        # Unknown provider/preparation outcomes remain dispatching; never resend.
        _unverified(operation_id)
    if operations.strict_json_roundtrip(result) is None:
        _unverified(operation_id)
    result['seal'] = decisions._state_digest({
        'operation_id': operation_id, 'request_digest': digest, 'result': result})
    if not operations.mark_status(record_id, operations.SUCCEEDED,
            expected_status=operations.DISPATCHING, expected_payload_sha256=digest,
            result=result, db_factory=factory, transition_admission=admission):
        _unverified(operation_id)
    with factory() as fresh:
        row = fresh.get(TaskOperationRecord, record_id)
        if (not _matches(row, operation_id, actor, digest)
                or row.status != operations.SUCCEEDED
                or not _dispatch_matches(fresh, row, actor, digest)):
            _unverified(operation_id)
        checked = _read_result(row.result_json, operation_id, digest)
    checked['llm'] = warm_llm
    return checked


def _read_result(result, operation_id, digest):
    if not isinstance(result, dict) or not isinstance(result.get('seal'), str):
        _unverified(operation_id)
    material = {k: v for k, v in result.items() if k != 'seal'}
    expected = decisions._state_digest({'operation_id': operation_id,
        'request_digest': digest, 'result': material})
    if not hmac.compare_digest(expected, result['seal']):
        _unverified(operation_id)
    if result.get('outcome') == 'refused':
        raise HTTPException(int(result['http_status']), detail=result['detail'])
    if result.get('outcome') != 'prepared' or not isinstance(result.get('prepared'), dict):
        _unverified(operation_id)
    return {**copy.deepcopy(result['prepared']), 'dispatch_operation_id': _dispatch_id(operation_id)}
