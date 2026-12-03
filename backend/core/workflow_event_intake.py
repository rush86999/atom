"""Durable workflow admission after a connector verifies an inbound delivery.

This internal entry is not an authentication boundary. Callers must verify the
provider delivery and resolve its exact connection before invoking it. Neither
payload ownership claims nor a first-active connection may supply that identity.
The existing pending worker owns dispatch; this module adds no queue or runner.
"""
from dataclasses import fields

from core.execution_state_manager import get_state_manager
from core.workflow_event_admission import (
    EventAdmissionError, EventAdmissionReceipt, EventScopeConflict, ReservationResult,
    WorkflowEvent, WorkflowEventAdmissionCoordinator,
)


def _receipt_from_state(state):
    admission = (state.get('context') or {}).get('_atom_event_admission')
    if not isinstance(admission, dict) or admission.get('execution_id') != state.get('execution_id'):
        raise EventAdmissionError('Stored event receipt is unavailable')
    event_inputs = (state.get('input_data') or {}).get('event')
    has_input_time = isinstance(event_inputs, dict) and 'occurred_at' in event_inputs
    if has_input_time != ('occurred_at' in admission):
        raise EventAdmissionError('Stored event occurrence proof is incomplete')
    try:
        material = {field.name: admission[field.name] for field in fields(EventAdmissionReceipt)
                    if field.name not in ('input_data', 'occurred_at')}
        if 'occurred_at' in admission:
            if not isinstance(admission['occurred_at'], str) or not admission['occurred_at']:
                raise EventAdmissionError('Stored event occurrence time is incomplete')
            if event_inputs['occurred_at'] != admission['occurred_at']:
                raise EventAdmissionError('Stored event occurrence material differs')
            material['occurred_at'] = admission['occurred_at']
        return EventAdmissionReceipt(**material, input_data=state.get('input_data') or {})
    except (KeyError, TypeError) as exc:
        raise EventAdmissionError('Stored event receipt is incomplete') from exc


async def admit_verified_source_event(db, *, connection_id, source, event_type,
                                      provider_event_id, payload, expected_identity=None, source_guard=None, occurred_at=None, reservation_audit=False):
    """Reserve matching saved workflows under the authoritative connection owner.

    ``provider_event_id`` identifies a delivery/event, not a mutable resource.
    Retries reconcile the original receipt before current enablement checks.
    The current actor and connection are checked even on retries.
    """
    from core.models import User, UserConnection
    from sqlalchemy import update
    from core.connection_service import ConnectionService
    from core import workflow_endpoints
    from core.workflow_event_worker import (
        _load_current_actor, _actor_is_active, _actor_has_run_permission,
    )

    if type(reservation_audit) is not bool:
        raise EventAdmissionError('Native reservation contract is unavailable')
    if source_guard is not None and not callable(source_guard):
        raise EventAdmissionError('Source proof guard is unavailable')
    if any(not isinstance(v, str) or not v.strip()
           for v in (connection_id, source, event_type, provider_event_id)):
        raise EventAdmissionError('Exact source and provider event identity are required')
    row = db.query(
        UserConnection.id, UserConnection.user_id, UserConnection.tenant_id,
        UserConnection.workspace_id, UserConnection.integration_id,
    ).filter(UserConnection.id == connection_id,
             UserConnection.integration_id == source,
             UserConnection.status == 'active').first()
    if row is None:
        raise EventAdmissionError('Source connection is unavailable')
    actor = _load_current_actor(db, row.user_id)
    if actor is None or not _actor_is_active(actor) or not _actor_has_run_permission(actor):
        raise EventAdmissionError('Source owner is unavailable')
    connection = ConnectionService.get_scoped_connection_metadata(
            db, user_id=str(actor.id), tenant_id=getattr(actor, 'tenant_id', None),
            workspace_id=getattr(actor, 'workspace_id', None),
            connection_id=connection_id, integration_id=source)
    if connection is None:
        raise EventAdmissionError('Source connection owner scope has changed')
    identity = workflow_endpoints._caller_scope(actor)
    if expected_identity is not None and expected_identity != identity:
        raise EventScopeConflict('Verified source owner no longer matches the current connection')
    authority = {name: getattr(actor, name) for name in
                 ('id', 'role', 'status', 'is_active', 'tenant_id', 'workspace_id')}

    async def claim_authority(session):
        principal = await session.execute(update(User).where(*(
            getattr(User, name) == value for name, value in authority.items()
        )).values(status=User.status, updated_at=User.updated_at))
        target = await session.execute(update(UserConnection).where(*(
            getattr(UserConnection, name) == value for name, value in connection.items()
        )).values(status=UserConnection.status, updated_at=UserConnection.updated_at))
        if principal.rowcount != 1 or target.rowcount != 1:
            raise EventScopeConflict('Verified source authority changed before reservation')
        if source_guard is not None:
            await session.run_sync(source_guard)

    # This also covers receipt-only replay: stale ORM snapshots cannot certify
    # current authority. New reservations repeat the claim in their insert TX.
    manager = get_state_manager()
    await manager.verify_event_authority(claim_authority)
    event = WorkflowEvent(tenant_id=identity['tenant_id'], workspace_id=identity['workspace_id'],
                          owner_id=identity['user_id'], connection_id=connection_id,
                          source=source, event_type=event_type,
                          provider_event_id=provider_event_id, payload=payload, occurred_at=occurred_at)
    # Corrupt/unavailable catalog must remain an error, never an empty success.
    workflows = workflow_endpoints.load_workflows_strict()

    async def lookup(key):
        state = await manager.get_execution_state(key.event_id)
        if reservation_audit:
            from core.workflow_event_reservation_audit import verify
            async def proof(session):
                await session.run_sync(lambda db: verify(db, key.event_id, state, identity))
            await manager.verify_event_authority(proof)
        if not state:
            return None
        receipt = _receipt_from_state(state)
        if receipt.owner_id != identity['user_id']:
            raise EventScopeConflict('Original event receipt belongs to a different owner')
        return receipt

    async def reserve(candidate):
        admission = candidate.admission_context
        if reservation_audit:
            from core.workflow_event_reservation_audit import MARKER, audit_id
            admission = dict(admission, **{MARKER: audit_id(candidate.event_id)})
        async def claim_reservation(session):
            await claim_authority(session)
            if candidate.occurred_at is not None:
                from core.workflow_event_admission import payload_digest
                # Recheck current saved policy at the actual reservation
                # boundary. The existing worker repeats the complete snapshot
                # preflight before any effect, including edits after this read.
                current = [item for item in workflow_endpoints.load_workflows_strict()
                    if str(item.get('id') or item.get('workflow_id')) == candidate.workflow_id]
                if len(current) != 1 or payload_digest(current[0]) != payload_digest(candidate.workflow_snapshot):
                    raise EventScopeConflict('Workflow policy changed before event reservation')
            if reservation_audit:
                from core.workflow_event_reservation_audit import stage
                await session.run_sync(lambda db: stage(db, candidate, identity))
        state, created = await manager.reserve_event_execution(
            candidate.workflow_id, dict(candidate.input_data), execution_id=candidate.event_id,
            identity=identity, admission=admission,
            reservation_guard=claim_reservation)
        if reservation_audit:
            from core.workflow_event_reservation_audit import verify
            async def proof(session):
                await session.run_sync(lambda db: verify(db, candidate.event_id, state, identity))
            await manager.verify_event_authority(proof)
        winner = _receipt_from_state(state)
        if winner.owner_id != identity['user_id']:
            raise EventScopeConflict('Original event receipt belongs to a different owner')
        return ReservationResult(winner, created=created)

    coordinator = WorkflowEventAdmissionCoordinator(lookup, reserve)
    admitted = []
    for workflow in workflows:
        if (workflow.get('event_binding_version') != 1
                or workflow.get('created_by') != identity['user_id']
                or workflow.get('tenant_id') != identity['tenant_id']
                or workflow.get('workspace_id') != identity['workspace_id']):
            continue
        result = await coordinator.admit(event, workflow)
        if result is not None:
            admitted.append({'workflow_id': result.receipt.workflow_id,
                             'execution_id': result.event_id,
                             'status': 'already_applied' if result.duplicate else 'admitted'})
    return admitted


async def admit_verified_observation(db, *, observation, observation_arguments, session_factory=None):
    """One sealed projection/claim path for callback and catch-up producers.

    Observation material and occurrence always come from the same immutable
    snapshot; producers cannot accidentally omit temporal metadata or weaken
    the existing generic admission entry for legacy integrations.
    """
    from core.workflow_event_observation import Observation, claim_observation
    if not isinstance(observation, Observation) or not isinstance(observation_arguments, dict):
        raise EventAdmissionError('Verified observation is unavailable')
    document = observation_arguments.get('document')
    if not isinstance(document, dict):
        raise EventAdmissionError('Verified observation scope is unavailable')
    if 'event_reservation_version' in document and (type(document['event_reservation_version']) is not int
            or document['event_reservation_version'] != 1):
        raise EventAdmissionError('Native reservation contract is unavailable')
    def sealed_guard(session):
        claim_observation(session, expected=observation, **observation_arguments)
    from core.workflow_event_source_upgrade import is_historical_observation
    from core.workflow_event_source_receipt import verify_enrollment_receipt
    if is_historical_observation(document,observation.occurred_at):
        sealed_guard(db)
        verify_enrollment_receipt(db,document)
        return [{'status':'ignored','reason':'before_contract_cutoff'}]
    from core.assignment_observation_intake import admit_bound_assignment_observation, is_bound_assignment_reply
    if is_bound_assignment_reply(observation):
        if session_factory is None:
            from sqlalchemy.orm import sessionmaker
            session_factory = sessionmaker(bind=db.get_bind())
        with session_factory() as source_session:
            sealed_guard(source_session)
        result = await admit_bound_assignment_observation(
            observation, observation_arguments, sessions=session_factory,
        )
        if result['status'] in ('resolved', 'resumed'):
            return [{'status': 'assignment_reply_accepted', 'assignment_run_id': result['run_id']}]
        if result['status'] == 'already_applied':
            return [{'status': 'already_applied', 'assignment_run_id': result['run_id']}]
        return [{'status': 'ignored', 'reason': result.get('reason', 'reply_wait_changed')}]
    return await admit_verified_source_event(db, connection_id=document['connection_id'],
        source=document['source'], expected_identity=document['identity'], source_guard=sealed_guard,
        reservation_audit=document.get('event_reservation_version') == 1,
        **observation.event)
