"""Original employee proposal over the existing durable operation ledger.

This is a preparation adapter, not a task runner. A dispatching/unknown proposal
is never automatically repeated. Task creation and execution retain their owners.
"""
from types import SimpleNamespace
import copy
import hmac

from fastapi import HTTPException
from sqlalchemy import update, cast, Text
from sqlalchemy.exc import IntegrityError

from core import agent_decision_write_service as decisions
from core import outbound_operation_claim as operations
from core.models import TaskOperationRecord, UserRole

KIND = 'generic:agent:employee_original_preparation'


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
    if status == operations.SUCCEEDED:
        return _read_result(result, operation_id, digest)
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
            db_factory=factory, transition_admission=admission):
        _unverified(operation_id)
    # No model/compile work precedes the winning durable dispatch admission.
    warm_llm = None
    try:
        prepared = await prepare(principal)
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
        if not _matches(row, operation_id, actor, digest) or row.status != operations.SUCCEEDED:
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
    return copy.deepcopy(result['prepared'])
