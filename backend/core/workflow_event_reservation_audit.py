"""Original native reservation proof in the existing audit ledger.

The caller stages this row in the SAME transaction as WorkflowExecution insert.
Its stable id prevents a retained proof from being treated as a new event after
execution loss. Legacy source contracts are not silently upgraded.
"""
import json
import uuid
from sqlalchemy import update
from core.models import AuditLog, WorkflowExecution
from core.workflow_event_admission import EventAdmissionError, payload_digest
from core.execution_state_manager import EXECUTION_SCOPE_KEY, EVENT_ADMISSION_KEY

MARKER = 'reservation_audit_id'


def audit_id(event_id):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'atom:native-event-reservation:' + event_id))


def _fields(identity, workflow_id):
    return dict(event_type='workflow_event_reserved', action='reserve_workflow_event',
        user_id=identity['user_id'], tenant_id=identity['tenant_id'], workspace_id=identity['workspace_id'],
        resource=workflow_id, success=True, security_level='INFO', threat_level='NONE')


def _metadata(state):
    admission = state['context'][EVENT_ADMISSION_KEY]
    return dict(execution_id=state['execution_id'],
        result_digest=payload_digest(dict(admission=admission, input_data=state['input_data'])))


def stage(db, candidate, identity):
    marker = audit_id(candidate.event_id)
    # Never certify a replacement when the exact original proof already exists.
    if db.query(AuditLog.id).filter(AuditLog.id == marker).first() is not None:
        physical = db.query(WorkflowExecution).filter(WorkflowExecution.execution_id == candidate.event_id).one_or_none()
        original = None if physical is None else dict(execution_id=candidate.event_id,
            context=json.loads(physical.context), input_data=json.loads(physical.input_data))
        verify(db, candidate.event_id, original, identity)
        # The subsequent PK insert loses normally; the manager returns this
        # verified original and the coordinator checks the incoming material.
        return original['context'][EVENT_ADMISSION_KEY]
    admission = dict(candidate.admission_context, **{MARKER: marker})
    inputs = dict(candidate.input_data)
    inputs.pop(EVENT_ADMISSION_KEY, None)
    inputs[EXECUTION_SCOPE_KEY] = dict(identity)
    state = dict(execution_id=candidate.event_id, context={EVENT_ADMISSION_KEY: admission}, input_data=inputs)
    db.add(AuditLog(id=marker, **_fields(identity, candidate.workflow_id),
        description='Original native workflow event reservation',
        metadata_json=json.dumps(_metadata(state), sort_keys=True)))
    return admission


def verify(db, event_id, state, identity):
    marker = audit_id(event_id)
    row = db.query(AuditLog).filter(AuditLog.id == marker).one_or_none()
    if state is None:
        if row is not None:
            raise EventAdmissionError('Original event reservation is missing; do not repeat')
        return
    try:
        admission = state['context'][EVENT_ADMISSION_KEY]
        fields = _fields(identity, admission['workflow_id'])
        if (row is None or admission.get(MARKER) != marker
                or state['execution_id'] != event_id
                or state['input_data'].get(EXECUTION_SCOPE_KEY) != identity
                or any(type(getattr(row,k)) is not type(v) or getattr(row,k) != v for k,v in fields.items())
                or json.loads(row.metadata_json) != _metadata(state)):
            raise ValueError()
        changed = db.execute(update(AuditLog).where(AuditLog.id == marker,
            AuditLog.metadata_json == row.metadata_json,
            *(getattr(AuditLog,k) == v for k,v in fields.items())
        ).values(metadata_json=AuditLog.metadata_json).execution_options(synchronize_session=False))
        physical = db.query(WorkflowExecution).filter(WorkflowExecution.execution_id == event_id).one_or_none()
        if (changed.rowcount != 1 or physical is None or physical.workflow_id != admission['workflow_id']
                or physical.tenant_id != identity['tenant_id'] or physical.user_id != identity['user_id']
                or physical.owner_id != identity['user_id']
                or json.loads(physical.input_data) != state['input_data']
                or json.loads(physical.context).get(EVENT_ADMISSION_KEY) != admission):
            raise ValueError()
        target = db.execute(update(WorkflowExecution).where(
            WorkflowExecution.execution_id == physical.execution_id,
            WorkflowExecution.context == physical.context, WorkflowExecution.input_data == physical.input_data,
            WorkflowExecution.workflow_id == physical.workflow_id,
            WorkflowExecution.tenant_id == physical.tenant_id, WorkflowExecution.user_id == physical.user_id,
            WorkflowExecution.owner_id == physical.owner_id,
        ).values(updated_at=WorkflowExecution.updated_at).execution_options(synchronize_session=False))
        if target.rowcount != 1:
            raise ValueError()
    except Exception:
        raise EventAdmissionError('Original event reservation proof is unavailable') from None
