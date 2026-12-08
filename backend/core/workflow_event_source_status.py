"""Safe owner status from existing durable proofs, without provider I/O.

Status never allocates operations, refreshes credentials or retries setup. Its
conditional no-op proof claims preserve target values and timestamps. The caller
owns the transaction; only explicit, verified setup intent can permit retry.
"""
from datetime import datetime, timezone
from core import workflow_event_source_registration as registry
from core import workflow_event_source_renewal as renewal
from core import outbound_operation_claim as operations
from core.workflow_event_source_binding import snapshot, claim
from core.workflow_event_source_receipt import verify_enrollment_intent, verify_enrollment_receipt
from core.models import TaskOperationRecord

UNVERIFIED = {'delivery_status': 'unverified', 'recovery_status': 'unverified',
              'setup_repeat_allowed': False}


def _prepared(db, document, adapter, now):
    rows = db.query(TaskOperationRecord.id, TaskOperationRecord.status,
                   TaskOperationRecord.result_json).filter(
        TaskOperationRecord.operation_id == document['operation_id']).all()
    if len(rows) != 1:
        return dict(UNVERIFIED)
    row = rows[0]
    expiry = renewal._time(adapter.material(document)['expires_at'])
    if row.status == operations.SUCCEEDED:
        verify_enrollment_receipt(db, document, receipt=row.result_json, adapter=adapter)
        return dict(delivery_status='expired' if expiry <= now else 'confirmation_pending',
                    recovery_status='not_started', setup_repeat_allowed=False)
    verify_enrollment_intent(db, document, row.id, row.status, adapter=adapter)
    retry = row.status == operations.CLAIMED and expiry > now
    if retry:
        try:
            grant = snapshot(db, document['identity']['user_id'], document['connection_id'], document['source'])
            claim(db, grant)
        except registry.SourceRegistrationError as exc:
            if exc.code in ('SOURCE_CREDENTIALS_UNAVAILABLE', 'SOURCE_ACCESS_TOKEN_UNAVAILABLE', 'SOURCE_CREDENTIALS_EXPIRED'):
                return dict(delivery_status='waiting_credentials', recovery_status='not_started', setup_repeat_allowed=False)
            raise
    status = ('expired' if expiry <= now else 'setup_pending' if retry else
              'setup_refused' if row.status == operations.FAILED_BEFORE_EFFECT else 'confirmation_pending')
    return dict(delivery_status=status, recovery_status='not_started', setup_repeat_allowed=retry)


def source_status(document, adapter, *, db_factory, now=None):
    """Additive display proof only; registered transport is not task success."""
    try:
        at = datetime.now(timezone.utc) if now is None else renewal._time(now)
        with db_factory() as db:
            actor, identity, connection = registry._authority(db, document['identity']['user_id'],
                document['connection_id'], document['source'], require_manage=True)
            if identity != document['identity']:
                return dict(UNVERIFIED)
            registry._claim(db, actor, connection)
            registry.claim_delivery_registration(db, document)
            if type(document.get('enabled')) is not bool:
                return dict(UNVERIFIED)
            if document.get('phase') == 'prepared':
                return _prepared(db, document, adapter, at)
            if document['enabled'] is False:
                if 'pending_contract_upgrade' in document:
                    return dict(delivery_status='upgrade_pending', recovery_status='paused',
                        setup_repeat_allowed=False, contract_upgrade_allowed=False,
                        contract_upgrade_pending=True)
                return dict(delivery_status='disabled', recovery_status='paused', setup_repeat_allowed=False)
            if document.get('phase') != 'registered':
                return dict(UNVERIFIED)
            expiry = renewal._time(renewal._current_plan(document, adapter)['expires_at'])
            credentials = True
            try:
                grant = snapshot(db, document['identity']['user_id'], document['connection_id'],
                                 document['source'], require_manage=True)
                claim(db, grant)
            except registry.SourceRegistrationError as exc:
                if exc.code not in ('SOURCE_CREDENTIALS_UNAVAILABLE', 'SOURCE_ACCESS_TOKEN_UNAVAILABLE',
                                    'SOURCE_CREDENTIALS_EXPIRED'):
                    return dict(UNVERIFIED)
                credentials = False
            requests = document.get('lifecycle_requests', {})
            if not isinstance(requests, dict):
                return dict(UNVERIFIED)
            delivery = 'expired' if expiry <= at else 'waiting_credentials' if not credentials else 'registered'
            intent = document.get('pending_lease')
            if intent is not None:
                renewal._verify_intent(document, intent)
                renewal._inspect_operation(db, document, intent)
                row = db.query(TaskOperationRecord.status).filter(
                    TaskOperationRecord.operation_id == intent['operation_id']).one()
                if delivery == 'registered':
                    delivery = 'renewal_refused' if row.status == operations.FAILED_BEFORE_EFFECT else 'renewal_pending'
            elif 'reauthorizationRequired' in requests and delivery == 'registered':
                delivery = 'renewal_pending'
            if 'subscriptionRemoved' in requests:
                delivery = 'recovery_required'
            contract = document.get('event_reservation_version')
            if contract is None:
                recovery = 'legacy_limited'
            elif type(contract) is not int or contract != 1:
                return dict(UNVERIFIED)
            else:
                if type(document.get('event_observation_version')) is not int or document['event_observation_version'] != 1:
                    return dict(UNVERIFIED)
                if getattr(adapter, 'delta_proves_creation', True) is not True:
                    # Calendar-view delta is observation coverage only. It never
                    # proves recovery of a missed creation, and a pending
                    # ``missed`` challenge remains visible.
                    recovery = 'coverage_only'
                else:
                    from core.workflow_event_source_catchup import _prove_checkpoint, _state
                    _prove_checkpoint(db, document)
                    state = _state(document)
                    if state['cursor'] is not None:
                        adapter.validate_delta_cursor(document['provider_binding'], state['cursor'])
                    if state['pending'] is not None:
                        adapter.validate_delta_cursor(document['provider_binding'], state['pending']['cursor'])
                    recovery = ('reset_required' if state['reset_required'] else
                        'catching_up' if state['pending'] is not None else
                        'pending' if 'missed' in requests else
                        'caught_up' if state['complete'] else 'not_started')
            result = dict(delivery_status=delivery, recovery_status=recovery, setup_repeat_allowed=False)
            if getattr(adapter, 'delta_proves_creation', True) is not True:
                result['recovery_creation_coverage'] = False
            result['event_contract_version'] = 0 if contract is None else 1
            from core.workflow_event_source_upgrade import contract_epoch
            result['contract_upgrade_completed'] = contract_epoch(document) is not None
            upgrade_allowed = (contract is None and delivery == 'registered' and credentials
                and 'event_observation_version' not in document and 'source_options' not in document
                and document.get('pending_lease') is None and document.get('pending_transport') is None
                and callable(getattr(adapter,'provider_binding',None)))
            if upgrade_allowed and document.get('provider_binding') is None:
                # This is a local eligibility view, never a new native proof.
                # Verification is explicit; destructive consent remains separate.
                from core import workflow_event_source_ownership as ownership
                result.update(ownership_verified=False,ownership_verification_allowed=False)
                try:
                    issuer=ownership._current_issuer(db,document,grant,adapter)
                    if ownership._SLOT not in document:
                        result['ownership_verification_allowed']=True
                    else:
                        proof=ownership.verify_ownership_proof(db,document)
                        same=(proof['authority']=={key:grant[key] for key in ('actor','connection','credential_commitment')}
                            and proof['issuer']['application']==issuer['application'])
                        result['ownership_verified']=bool(same)
                        result['ownership_verification_allowed']=not same
                        if same:result['ownership_operation_id']=proof['operation_id']
                except Exception:
                    # Missing/corrupt evidence is unavailable, not a reason to
                    # refresh credentials or repair the proof on a GET request.
                    result.update(ownership_verified=False,ownership_verification_allowed=False)
                upgrade_allowed=result['ownership_verified']
            elif upgrade_allowed:
                try: adapter.provider_binding(document.get('provider_binding'))
                except Exception: upgrade_allowed = False
            result['contract_upgrade_allowed'] = bool(upgrade_allowed)
            from core.workflow_event_source_transport import generation, _inspect_pending, _authority
            current_generation = generation(document)
            if 'pending_transport' in document:
                _, pending_status, _ = _inspect_pending(db,document)
                intent = document['pending_transport']['intent']
                result['delivery_status'] = ('replacement_refused' if pending_status == operations.FAILED_BEFORE_EFFECT
                    else 'replacement_pending' if credentials else 'waiting_credentials')
                result['delivery_generation'] = current_generation
                changed = bool(credentials and _authority(grant) != intent['authority'])
                expired = renewal._time(adapter.material(intent['plan_document'])['expires_at']) <= at
                same_scope = bool(credentials and renewal._same_source_scope(document,intent,
                    grant['identity'],grant['actor'],grant['connection']))
                result['replacement_continue_allowed'] = bool(same_scope
                    and pending_status in (operations.CLAIMED,operations.FAILED_BEFORE_EFFECT)
                    and (pending_status == operations.CLAIMED or changed or expired))
                if result['replacement_continue_allowed']:
                    result['delivery_status'] = 'replacement_ready'
            elif (delivery in ('expired','recovery_required') and credentials
                    and document.get('pending_lease') is None
                    and document.get('event_observation_version') == 1
                    and document.get('event_reservation_version') == 1
                    and registry.source_options_match(document, adapter)
                    and callable(getattr(adapter,'inspect_subscription',None))):
                result['replacement_allowed'] = True
                result['delivery_generation'] = current_generation
            if current_generation or result['contract_upgrade_completed']:
                result['history_gap_acknowledged'] = True
            if recovery == 'reset_required':
                result['recovery_revision'] = state['revision']
                result['recovery_restart_allowed'] = bool(delivery == 'registered' and credentials
                    and document.get('pending_transport') is None
                    and document.get('pending_lease') is None and state['pending'] is None
                    and document.get('event_observation_version') == 1
                    and registry.source_options_match(document, adapter)
                    and callable(getattr(adapter,'read_delta_page',None)))
            if 'recovery_gap' in document:
                from core.workflow_event_source_recovery import prove_current_gap
                prove_current_gap(db,document)
                result['history_gap_acknowledged'] = True
            return result
    except Exception:
        # No raw SQL, cipher/provider material or internal diagnostics in display.
        return dict(UNVERIFIED)
