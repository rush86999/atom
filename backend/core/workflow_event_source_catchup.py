"""One bounded catch-up page in the existing source document and worker.

Provider I/O precedes local transactions. Pending pages survive partial event
admission; the cursor moves only after independent original receipt claims.
No cross-store transaction or provider-history reconstruction is implied.
"""
import json
import uuid
from sqlalchemy import update
from core import workflow_event_source_registration as registry
from core import workflow_endpoints as workflows
from core.workflow_event_source_enrollment import source_credentials, verify_source_subscription
from core.workflow_event_source_binding import snapshot, claim
from core.workflow_event_source_renewal import _write
from core.workflow_event_source_adapters import DeltaResetRequired
from core.workflow_event_observation import read_observation, store_observation, claim_observation
from core.workflow_event_intake import admit_verified_observation, _receipt_from_state
from core.workflow_event_admission import WorkflowEvent, WorkflowEventAdmissionCoordinator
from core.execution_state_manager import get_state_manager, EXECUTION_SCOPE_KEY
from core.connection_service import ConnectionService
from core.models import WorkflowExecution, AuditLog, TenantSetting

_SCHEMA = 'workflow.source_catchup.v1'
MAX_ITEMS_PER_TICK = 5


def _error(code='SOURCE_CATCHUP_UNVERIFIED'):
    return registry.SourceRegistrationError(code)


def _binding(document):
    binding = {key: document[key] for key in ('identity', 'connection_id', 'source',
            'operation_id', 'provider_binding', 'source_options')}
    domain = registry.document_domain(document)
    if domain is not None:
        binding['domain'] = domain
    return binding


def _checkpoint_id(document, revision):
    key = registry._digest(_binding(document))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'atom:source-catchup:' + key + ':' + str(revision)))


_TRANSITIONS = {
    'workflow_event_source_transport_prepared':'prepare_workflow_event_source_transport',
    'workflow_event_source_transport_activated':'replace_workflow_event_source',
    'workflow_event_source_renewal_prepared':'prepare_workflow_event_source_renewal',
    'workflow_event_source_renewed':'renew_workflow_event_source',
    'workflow_event_source_lifecycle_received':'record_workflow_event_source_lifecycle',
}


def _claim_checkpoint_audit(db, document, revision, result_digest):
    """Claim a current or historical checkpoint and its optional source writer.

    A lifecycle/lease change retains cursor coverage but changes the whole source
    digest. Its new checkpoint must join that exact source transition, not accept
    an unrelated digest or mutate the original checkpoint.
    """
    fields = dict(event_type='workflow_event_source_catchup_checkpoint',
        action='checkpoint_workflow_event_source_catchup', user_id=document['identity']['user_id'],
        tenant_id=document['identity']['tenant_id'], workspace_id=document['identity']['workspace_id'],
        resource=document['connection_id'], success=True, security_level='INFO', threat_level='NONE')
    expected = registry.audit_metadata(document, dict(operation_id=document['operation_id'], source=document['source'],
        request_digest=document['request_digest'], result_digest=result_digest))
    def claim_row(record, predicates, metadata):
        if (record is None or any(type(getattr(record,k)) is not type(v) or getattr(record,k) != v
                                  for k,v in predicates.items())
                or json.loads(record.metadata_json) != metadata):
            raise _error('SOURCE_CATCHUP_CHECKPOINT_REFUTED')
        changed = db.execute(update(AuditLog).where(AuditLog.id == record.id,
            AuditLog.metadata_json == record.metadata_json,
            *(getattr(AuditLog,k) == v for k,v in predicates.items())
        ).values(metadata_json=AuditLog.metadata_json).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise _error('SOURCE_CATCHUP_CHECKPOINT_CHANGED')
    row = db.get(AuditLog,_checkpoint_id(document,revision))
    if row is None:
        raise _error('SOURCE_CATCHUP_CHECKPOINT_REFUTED')
    metadata = json.loads(row.metadata_json)
    if isinstance(metadata,dict) and 'source_transition' in metadata:
        parent = metadata['source_transition']
        if (set(metadata) != set(expected) | {'source_transition'} or not isinstance(parent,dict)
                or set(parent) != {'audit_id','event_type','action'}
                or type(parent['audit_id']) is not str or not parent['audit_id']
                or type(parent['event_type']) is not str or type(parent['action']) is not str
                or parent['event_type'] not in _TRANSITIONS
                or _TRANSITIONS[parent['event_type']] != parent['action']):
            raise _error('SOURCE_CATCHUP_CHECKPOINT_REFUTED')
        parent_fields = dict(fields,event_type=parent['event_type'],action=parent['action'])
        parent_row=db.get(AuditLog,parent['audit_id'])
        parent_expected=dict(expected)
        if parent['event_type']=='workflow_event_source_transport_prepared' and parent_row is not None:
            from core.workflow_event_source_transport import validate_predecessor
            parent_metadata=json.loads(parent_row.metadata_json)
            parent_expected['source_predecessor']=validate_predecessor(parent_metadata.get('source_predecessor'))
        claim_row(parent_row,parent_fields,parent_expected)
        expected = dict(expected,source_transition=parent)
    claim_row(row,fields,expected)


def _prove_checkpoint(db, document):
    from core.workflow_event_source_recovery import prove_current_gap
    prove_current_gap(db, document)
    if 'catchup' not in document:
        if db.query(AuditLog.id).filter(AuditLog.id == _checkpoint_id(document, 1)).first() is not None:
            raise _error('SOURCE_CATCHUP_STATE_MISSING')
        return
    state = _state(document)
    _claim_checkpoint_audit(db,document,state['revision'],registry._digest(document))
    if db.query(AuditLog.id).filter(AuditLog.id == _checkpoint_id(document,state['revision']+1)).first() is not None:
        raise _error('SOURCE_CATCHUP_CHECKPOINT_REFUTED')
    groups = [state['last_coverage']]
    if state['pending'] is not None:
        groups.append(state['pending']['coverage'])
    for coverage in (group for group in groups if group is not None):
        # Advancing again cannot silently forget proof for the last completed
        # page after its execution/cache evidence disappears.
        from core.workflow_event_reservation_audit import verify as verify_reservation
        for event_id in coverage['receipts']:
            execution = db.query(WorkflowExecution).filter(WorkflowExecution.execution_id == event_id).one_or_none()
            if execution is None:
                raise _error('SOURCE_CATCHUP_COVERAGE_MISSING')
            original = dict(execution_id=event_id,
                context=json.loads(execution.context), input_data=json.loads(execution.input_data))
            verify_reservation(db, event_id, original, document['identity'])
        for key in coverage['observations']:
            row = db.query(TenantSetting.setting_value).filter(TenantSetting.tenant_id == document['identity']['tenant_id'],
                TenantSetting.setting_key == key).one_or_none()
            if row is None:
                raise _error('SOURCE_CATCHUP_OBSERVATION_MISSING')
            material = json.loads(row.setting_value); scope = material['scope']
            observation = read_observation(db, document=document, event_type=scope['event_type'],
                provider_event_id=scope['provider_event_id'],
                guard=lambda session: registry.claim_delivery_registration(session, document))
            if observation is None or observation.key != key:
                raise _error('SOURCE_CATCHUP_OBSERVATION_REFUTED')
            expected = coverage.get('assignment_replies', {}).get(key)
            if expected is not None:
                from core.assignment_observation_intake import assignment_reply_proof
                if (expected['observation_id'] != observation.setting_id
                        or assignment_reply_proof(db, document['identity'], expected['run_id'],
                                                  observation.setting_id) != expected):
                    raise _error('SOURCE_CATCHUP_ASSIGNMENT_REPLY_REFUTED')


def _guard(document, grant):
    def check(db):
        claim(db, grant)
        registry.claim_delivery_registration(db, document)
        _prove_checkpoint(db, document)
    return check


def _state(document):
    if 'catchup' not in document:
        return dict(schema=_SCHEMA, binding=_binding(document), revision=0,
                    cursor=None, complete=False, pending=None, reset_required=None,
                    visited=[], last_coverage=None)
    try:
        wrapper = document['catchup']
        if (not isinstance(wrapper, dict) or set(wrapper) != {'schema', 'ciphertext'}
                or wrapper['schema'] != _SCHEMA or not isinstance(wrapper['ciphertext'], str)):
            raise _error()
        value = ConnectionService()._decrypt(wrapper['ciphertext'])
        if (not isinstance(value, dict) or set(value) != {'schema', 'binding', 'revision',
                'cursor', 'complete', 'pending', 'reset_required', 'visited', 'last_coverage'}
                or value['schema'] != _SCHEMA or value['binding'] != _binding(document)
                or type(value['revision']) is not int or value['revision'] < 1
                or type(value['complete']) is not bool
                or (value['cursor'] is not None and (type(value['cursor']) is not str or not value['cursor']))
                or value['reset_required'] not in (None, 'provider_reset', 'cursor_loop')
                or not isinstance(value['visited'], list)
                or any(type(x) is not str or len(x) != 64 for x in value['visited'])):
            raise _error()
        page = value['pending']
        if page is not None and (not isinstance(page, dict)
                or set(page) != {'input_cursor', 'cursor', 'complete', 'items', 'removed', 'processed', 'coverage'}
                or type(page['processed']) is not int or not 0 <= page['processed'] <= len(page.get('items', []))
                or page['input_cursor'] != value['cursor'] or type(page['cursor']) is not str
                or not page['cursor'] or type(page['complete']) is not bool
                or not isinstance(page['items'], list) or not isinstance(page['removed'], list)
                or len(page['items']) + len(page['removed']) > 100
                or any(type(x) is not str or not x for x in page['items'] + page['removed'])):
            raise _error()
        groups = [value['last_coverage']]
        if page is not None:
            if not isinstance(page['coverage'], dict) or len(page['coverage'].get('observations', [])) != page['processed']:
                raise _error()
            basis = {k:v for k,v in page.items() if k not in ('processed', 'coverage')}
            if page['coverage']['page_digest'] != registry._digest(basis):
                raise _error()
            groups.append(page['coverage'])
        for coverage in groups:
            if ((coverage is None and value['cursor'] is not None)
                    or (coverage is not None and (not isinstance(coverage, dict)
                        or set(coverage) - {'assignment_replies'} != {'page_digest', 'catalog_digest', 'observations', 'receipts'}
                        or any(type(coverage[k]) is not str or len(coverage[k]) != 64 for k in ('page_digest', 'catalog_digest'))
                        or any(not isinstance(coverage[k], list) or any(type(x) is not str or not x for x in coverage[k])
                               for k in ('observations', 'receipts'))))):
                raise _error()
            if coverage is not None:
                replies = coverage.get('assignment_replies', {})
                if (not isinstance(replies, dict) or not set(replies).issubset(coverage['observations'])
                        or any(not isinstance(receipt, dict)
                               or set(receipt) != {'run_id', 'observation_id', 'receipt_digest'}
                               or any(not isinstance(item, str) or not item for item in receipt.values())
                               or len(receipt['receipt_digest']) != 64 for receipt in replies.values())):
                    raise _error()
        return value
    except registry.SourceRegistrationError:
        raise
    except Exception:
        raise _error() from None


def _save(document, state, grant, factory, coverage=None):
    state = dict(state, revision=state['revision'] + 1)
    encrypted = ConnectionService()._encrypt(state)
    if not isinstance(encrypted, str) or not encrypted:
        raise _error()
    after = dict(document, catchup={'schema': _SCHEMA, 'ciphertext': encrypted})
    if coverage is not None and state['complete'] and state['pending'] is None and state['reset_required'] is None:
        requests = dict(document.get('lifecycle_requests', {}))
        challenge = requests.get('missed')
        if challenge is not None:
            material = challenge.get('material') if isinstance(challenge, dict) else None
            if (not isinstance(material, dict) or challenge.get('digest') != registry._digest(material)
                    or material.get('event') != 'missed' or material.get('source_operation_id') != document['operation_id']
                    or material.get('subscription_id') != document['provider_subscription_id']):
                raise _error('SOURCE_CATCHUP_LIFECYCLE_REFUTED')
            requests.pop('missed')
            history = list(document.get('lifecycle_history', []))
            if challenge['digest'] not in history:
                history.append(challenge['digest'])
            after.update(lifecycle_requests=requests, lifecycle_history=history[-32:])
    if _state(after) != state:
        raise _error('SOURCE_CATCHUP_INVALID_CHECKPOINT')
    committed = False
    try:
        with factory() as db:
            _guard(document, grant)(db)
            if coverage is not None:
                coverage(db, document)
            _write(db, document, after, 'workflow_event_source_catchup_checkpoint',
                   'checkpoint_workflow_event_source_catchup', audit_id=_checkpoint_id(document, state['revision']))
            committed = True  # commit was attempted; reconcile only this exact target
            db.commit()
    except registry.SourceRegistrationError:
        raise
    except Exception:
        if not committed:
            raise _error('SOURCE_CATCHUP_UNAVAILABLE') from None
    verified = registry.read_delivery_registration(document['connection_id'],
        document['operation_id'], domain=registry.document_domain(document),
        db_factory=factory)
    if verified != after:
        raise _error('SOURCE_CATCHUP_COMMIT_UNVERIFIED')
    with factory() as db:
        _guard(verified, grant)(db)
        if coverage is not None:
            coverage(db, verified)
        if _state(verified) != state:
            raise _error()
        db.commit()
    return verified, state


def _owned_catalog(document):
    identity = document['identity']
    return [w for w in workflows.load_workflows_strict()
        if w.get('event_binding_version') == 1 and w.get('created_by') == identity['user_id']
        and w.get('tenant_id') == identity['tenant_id'] and w.get('workspace_id') == identity['workspace_id']]


async def _receipts(document, observation, catalog):
    from core.workflow_event_source_upgrade import is_historical_observation
    from core.assignment_observation_intake import is_bound_assignment_reply
    if is_historical_observation(document,observation.occurred_at) or is_bound_assignment_reply(observation):
        return []
    identity = document['identity']; manager = get_state_manager()
    async def lookup(key):
        state = await manager.get_execution_state(key.event_id)
        return _receipt_from_state(state) if state is not None else None
    async def missing(candidate):
        raise _error('SOURCE_CATCHUP_COVERAGE_MISSING')
    coordinator = WorkflowEventAdmissionCoordinator(lookup, missing)
    event = WorkflowEvent(tenant_id=identity['tenant_id'], workspace_id=identity['workspace_id'],
        owner_id=identity['user_id'], connection_id=document['connection_id'],
        source=document['source'], **observation.event)
    receipts = []
    for workflow in catalog:
        result = await coordinator.admit(event, workflow)
        if result is not None:
            receipts.append(result.receipt)
    return receipts


def _coverage(document, grant, observations, receipts, catalog_digest, assignment_reply=None):
    def verify(db, current):
        if registry._digest(_owned_catalog(current)) != catalog_digest:
            raise _error('SOURCE_CATCHUP_POLICY_CHANGED')
        for observation in observations:
            claim_observation(db, expected=observation, document=current,
                event_type=observation.event_type, provider_event_id=observation.provider_event_id,
                guard=_guard(current, grant))
        identity = current['identity']
        if assignment_reply is not None:
            from core.assignment_observation_intake import assignment_reply_proof
            if assignment_reply_proof(db, identity, assignment_reply['run_id'],
                                      assignment_reply['observation_id']) != assignment_reply:
                raise _error('SOURCE_CATCHUP_ASSIGNMENT_REPLY_REFUTED')
        for expected in receipts:
            row = db.query(WorkflowExecution).filter(WorkflowExecution.execution_id == expected.event_id).one_or_none()
            if row is None:
                raise _error('SOURCE_CATCHUP_COVERAGE_MISSING')
            state = dict(execution_id=row.execution_id, context=json.loads(row.context),
                         input_data=json.loads(row.input_data))
            from core.workflow_event_reservation_audit import verify as verify_reservation
            verify_reservation(db, expected.event_id, state, identity)
            if (_receipt_from_state(state) != expected or row.workflow_id != expected.workflow_id
                    or row.tenant_id != identity['tenant_id'] or row.user_id != identity['user_id']
                    or row.owner_id != identity['user_id']
                    or state['input_data'].get(EXECUTION_SCOPE_KEY) != identity):
                raise _error('SOURCE_CATCHUP_COVERAGE_REFUTED')
    return verify


async def _catchup_source_once(connection_id, registration_id, adapter, *, db_factory,
                               domain=None):
    """Read/process at most one native page; existing worker owns scheduling."""
    document = registry.read_delivery_registration(connection_id, registration_id,
        domain=domain, db_factory=db_factory)
    for field in ('event_observation_version', 'event_reservation_version'):
        if field in document and (type(document[field]) is not int or document[field] != 1):
            raise _error('SOURCE_CATCHUP_CONTRACT_REFUTED')
    if (document.get('phase') != 'registered' or document.get('event_observation_version') != 1
            or document.get('event_reservation_version') != 1
            or not registry.source_options_match(document, adapter)
            or not callable(getattr(adapter, 'read_delta_page', None))):
        return {'status': 'unsupported'}
    if getattr(adapter, 'delta_proves_creation', True) is not True:
        # The shared catch-up lane owns creation recovery. Calendar-view delta
        # cannot prove a creation, so it must not run that path or satisfy a
        # ``missed`` lifecycle challenge. The observation gap stays explicit.
        return {'status': 'coverage_only'}
    with db_factory() as db:
        registry.claim_delivery_registration(db, document)
        _prove_checkpoint(db, document)
    if 'pending_transport' in document:
        return {'status':'transport_pending'}
    state = _state(document)
    if state['cursor'] is not None:
        adapter.validate_delta_cursor(document['provider_binding'], state['cursor'])
    if state['pending'] is not None:
        adapter.validate_delta_cursor(document['provider_binding'], state['pending']['cursor'])
    if state['reset_required'] is not None:
        return {'status': 'reset_required'}
    private = await source_credentials(document, adapter, db_factory)
    if not private:
        raise _error('SOURCE_CREDENTIALS_UNAVAILABLE')
    with db_factory() as db:
        grant = snapshot(db, document['identity']['user_id'], connection_id, document['source'],
                         expected_credentials=private, require_manage=False)
    observed = await adapter.read(document['provider_subscription_id'], private)
    if verify_source_subscription(adapter, document,
            {'subscription_id': document['provider_subscription_id']}, observed, db_factory) is not True:
        raise _error('SOURCE_CATCHUP_SUBSCRIPTION_UNVERIFIED')
    if state['pending'] is None:
        try:
            page = await adapter.read_delta_page(document['provider_binding'], private,
                                                state['cursor'], include_evidence=True)
        except DeltaResetRequired:
            document, state = _save(document, dict(state, reset_required='provider_reset'), grant, db_factory)
            return {'status': 'reset_required'}
        if (state['complete'] and page['complete'] and page['cursor'] == state['cursor']
                and not page['items'] and not page['removed']
                and not document.get('lifecycle_requests', {}).get('missed')):
            with db_factory() as db:
                _guard(document, grant)(db)
                db.commit()
            return {'status': 'caught_up', 'items': 0, 'reservations': 0}
        page = dict(input_cursor=state['cursor'], cursor=page['cursor'], complete=page['complete'],
                    items=[item['id'] for item in page['items']], removed=page['removed'])
        # A repeated terminal delta URL can be healthy; a continuation loop cannot.
        if not page['complete'] and registry._digest(page['cursor']) in state['visited']:
            document, state = _save(document, dict(state, reset_required='cursor_loop'), grant, db_factory)
            return {'status': 'reset_required'}
        page.update(processed=0, coverage=dict(page_digest=registry._digest(page),
            catalog_digest=registry._digest(_owned_catalog(document)), observations=[], receipts=[]))
        document, state = _save(document, dict(state, pending=page), grant, db_factory)
    page = state['pending']; catalog = _owned_catalog(document)
    catalog_digest = registry._digest(catalog)
    if page['coverage']['catalog_digest'] != catalog_digest:
        # Re-evaluate current rules against the same immutable page/observations;
        # preserve original execution identities, never silently skip new work.
        coverage = dict(page['coverage'], catalog_digest=catalog_digest, observations=[], receipts=[])
        page = dict(page, processed=0, coverage=coverage)
        document, state = _save(document, dict(state, pending=page), grant, db_factory)
    if type(MAX_ITEMS_PER_TICK) is not int or not 1 <= MAX_ITEMS_PER_TICK <= 100:
        raise _error('SOURCE_CATCHUP_BATCH_INVALID')
    for identifier in page['items'][page['processed']:page['processed'] + MAX_ITEMS_PER_TICK]:
        notification = adapter.delta_notification({'id': identifier}, document)
        reference = adapter.event_reference(notification, document)
        arguments = dict(document=document, **reference, guard=_guard(document, grant))
        with db_factory() as db:
            observation = read_observation(db, **arguments)
        if observation is None:
            event = await adapter.message_event(notification, private, document=document)
            if any(event.get(key) != value for key, value in reference.items()):
                raise _error('SOURCE_CATCHUP_EVENT_CHANGED')
            observation = store_observation(db_factory=db_factory, **arguments,
                payload=event['payload'], occurred_at=adapter.event_occurred_at(event))
        with db_factory() as db:
            admitted = await admit_verified_observation(
                db, observation=observation, observation_arguments=arguments, session_factory=db_factory,
            )
        assignment_reply = None
        if len(admitted) == 1 and admitted[0].get('assignment_run_id'):
            from core.assignment_observation_intake import assignment_reply_proof
            with db_factory() as db:
                assignment_reply = assignment_reply_proof(
                    db, document['identity'], admitted[0]['assignment_run_id'], observation.setting_id,
                )
        receipts = await _receipts(document, observation, catalog)
        covered = _coverage(document, grant, [observation], receipts, catalog_digest, assignment_reply)
        evidence = dict(page['coverage'], observations=page['coverage']['observations'] + [observation.key],
                        receipts=page['coverage']['receipts'] + [r.event_id for r in receipts])
        if assignment_reply is not None:
            evidence['assignment_replies'] = {
                **evidence.get('assignment_replies', {}), observation.key: assignment_reply,
            }
        page = dict(page, processed=page['processed'] + 1, coverage=evidence)
        document, state = _save(document, dict(state, pending=page), grant, db_factory, covered)
    if page['processed'] != len(page['items']):
        return {'status': 'catching_up', 'items': page['processed'],
                'reservations': len(page['coverage']['receipts'])}
    # The source guard claims all persisted per-item coverage again in this
    # transaction; only a complete page may change the opaque cursor.
    covered = _coverage(document, grant, [], [], catalog_digest)
    visited = [] if page['complete'] else state['visited'] + [registry._digest(page['cursor'])]
    if len(visited) > 1024:
        raise _error('SOURCE_CATCHUP_ROUND_LIMIT')
    updated = dict(state, pending=None, cursor=page['cursor'], complete=page['complete'], visited=visited,
        last_coverage=page['coverage'])
    document, state = _save(document, updated, grant, db_factory, covered)
    return {'status': 'caught_up' if state['complete'] else 'catching_up',
            'items': len(page['items']), 'reservations': len(page['coverage']['receipts'])}


async def catchup_source_once(connection_id, registration_id, adapter, *, db_factory,
                              domain=None):
    try:
        return await _catchup_source_once(connection_id, registration_id, adapter,
                                          db_factory=db_factory, domain=domain)
    except registry.SourceRegistrationError:
        raise
    except Exception:
        # Provider errors, ciphertext and database diagnostics stay private;
        # asyncio cancellation propagates (BaseException) to the worker owner.
        raise _error('SOURCE_CATCHUP_UNAVAILABLE') from None
