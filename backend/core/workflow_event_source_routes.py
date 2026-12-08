"""Authenticated setup and provider callbacks for registered workflow sources."""
import json
import os
from typing import Optional, Literal
from urllib.parse import quote, urlsplit
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, StrictInt, field_validator
from core.models import User, UserConnection, TenantSetting
from core.rbac_service import Permission, RBACService
from core.security_dependencies import require_permission
from core.connection_service import ConnectionService
from core import workflow_event_source_registration as registrations
from core.workflow_event_source_adapters import (
    canonical_source_domain,
    source_adapter,
    source_domain_catalog,
    source_event_catalog,
)
from core.workflow_event_source_enrollment import enroll_source, source_credentials
from core.workflow_event_intake import admit_verified_source_event, admit_verified_observation
from core.workflow_event_admission import EventPayloadConflict, EventScopeConflict
from core.workflow_event_worker import _actor_is_active

router = APIRouter(prefix='/event-sources', tags=['Workflow event sources'])


def _database_factory():
    from core.database import get_db_session
    return get_db_session


def _public_base():
    value = (os.getenv('ATOM_PUBLIC_WEBHOOK_BASE_URL') or os.getenv('ATOM_GRAPH_WEBHOOK_BASE_URL') or '').rstrip('/')
    try:
        url = urlsplit(value)
    except ValueError:
        raise HTTPException(503, detail={'code': 'SOURCE_CALLBACK_NOT_CONFIGURED',
            'verification': {'effect': 'none', 'status': 'unavailable'}}) from None
    if url.scheme != 'https' or not url.netloc or url.username or url.password or url.query or url.fragment:
        raise HTTPException(503, detail={'code': 'SOURCE_CALLBACK_NOT_CONFIGURED',
            'verification': {'effect': 'none', 'status': 'unavailable'}})
    return value


def _managed_actor(db, user):
    actor = db.query(User).filter(User.id == str(user.id)).first()
    if (actor is None or not _actor_is_active(actor)
            or not RBACService.check_permission(actor, Permission.WORKFLOW_MANAGE)):
        raise HTTPException(403, detail={'code': 'SOURCE_OWNER_UNAVAILABLE'})
    return actor


def _source_error(exc):
    code = exc.code
    status = 403 if code in ('SOURCE_OWNER_UNAVAILABLE', 'SOURCE_AUTHORITY_CHANGED') else (
        404 if code == 'SOURCE_CONNECTION_UNAVAILABLE' else 503)
    detail = {'code': code}
    if code == 'SOURCE_REGISTRATION_MISSING':
        detail['do_not_repeat'] = True
    return HTTPException(status, detail=detail)


def _selected_adapter(source, domain):
    """Select by explicit domain while keeping the default call shape legacy."""
    return source_adapter(source) if domain is None else source_adapter(source, domain=domain)


def _registration_view(db, factory, connection_id, source, domain, tenant_id):
    """Exact per-(connection, domain) durable registration display view."""
    setting = db.query(TenantSetting).filter(
        TenantSetting.tenant_id == tenant_id,
        TenantSetting.setting_key == registrations._key(connection_id, source, domain)).first()
    if setting is None:
        try:
            historical = registrations.source_history_exists(db, connection_id, source, domain)
        except Exception:
            historical = True
        return ({'phase': 'unverified', 'enabled': False,
                 'delivery_status': 'unverified', 'recovery_status': 'unverified',
                 'setup_repeat_allowed': False} if historical else None)
    try:
        raw = registrations._read_document(setting)
        verified = registrations.read_delivery_registration(
            connection_id, raw['operation_id'], domain=registrations.document_domain(raw),
            db_factory=factory)
        registration = registrations.public_registration(verified)
        from core.workflow_event_source_status import source_status
        registration.update(source_status(verified, _selected_adapter(source, domain),
                                          db_factory=factory))
        return registration
    except Exception:
        return {'phase': 'unverified', 'enabled': False,
                'delivery_status': 'unverified', 'recovery_status': 'unverified',
                'setup_repeat_allowed': False}


def _registration_domain_hint(factory, connection_id, source, registration_id):
    """Select the action adapter keyed by (connection, explicit domain).

    Only the candidate settings key is inspected; the action itself performs
    the full authority/lease verification and remains the only writer. This
    preserves the historical one-read effect boundary for default-domain
    actions while still locating a non-default document.
    """
    with factory() as db:
        for name in source_domain_catalog(source):
            domain = canonical_source_domain(source, name)
            setting = db.query(TenantSetting.setting_value).filter(
                TenantSetting.setting_key == registrations._key(
                    connection_id, source, domain)).first()
            if setting is None:
                continue
            try:
                parsed = json.loads(setting.setting_value)
            except (TypeError, ValueError):
                continue
            # Valid JSON can be a list, scalar or null; such a row carries no
            # operation id and is an unavailable hint, not a candidate.
            if not isinstance(parsed, dict):
                continue
            if parsed.get('operation_id') == registration_id:
                return domain
    return None


def _read_registration(factory, connection_id, registration_id):
    """Resolve a callback/action target by its server-issued registration id.

    The historical default key is tried first with its unchanged semantics.
    Only catalogued explicit domains for this exact connection are then tried;
    no tenant-wide scan or caller-supplied domain inference is used.
    """
    try:
        return registrations.read_delivery_registration(
            connection_id, registration_id, db_factory=factory)
    except registrations.SourceRegistrationError as exc:
        if exc.code != 'SOURCE_REGISTRATION_UNAVAILABLE':
            raise
        failure = exc
    with factory() as db:
        source = db.query(UserConnection.integration_id).filter(
            UserConnection.id == connection_id, UserConnection.status == 'active').scalar()
    if source:
        for name in source_domain_catalog(source):
            domain = canonical_source_domain(source, name)
            if domain is None:
                continue
            try:
                return registrations.read_delivery_registration(
                    connection_id, registration_id, domain=domain, db_factory=factory)
            except registrations.SourceRegistrationError as candidate:
                if candidate.code != 'SOURCE_REGISTRATION_UNAVAILABLE':
                    raise
    raise failure


@router.get('')
async def available_sources(user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    from core.workflow_endpoints import _caller_scope
    factory, catalog = _database_factory(), source_event_catalog()
    try:
        configured = bool(_public_base())
    except HTTPException:
        configured = False
    with factory() as db:
        actor = _managed_actor(db, user)
        identity = _caller_scope(actor)
        rows = db.query(UserConnection.id, UserConnection.connection_name,
                        UserConnection.integration_id).filter(
            UserConnection.user_id == str(actor.id), UserConnection.tenant_id == actor.tenant_id,
            UserConnection.workspace_id == actor.workspace_id, UserConnection.status == 'active').all()
        result = []
        for row in rows:
            if row.integration_id not in catalog:
                continue
            # Keep the historical top-level mail view unchanged and expose the
            # per-domain catalog separately for the picker.
            registration = _registration_view(db, factory, row.id, row.integration_id,
                                              None, identity['tenant_id'])
            domains = []
            for name, descriptor in source_domain_catalog(row.integration_id).items():
                domain = canonical_source_domain(row.integration_id, name)
                domains.append(dict(descriptor,
                    selected_domain=domain,
                    registration=_registration_view(db, factory, row.id, row.integration_id,
                                                    domain, identity['tenant_id'])))
            result.append({'connection_id': row.id, 'name': row.connection_name,
                           'source': row.integration_id,
                           'events': catalog[row.integration_id], 'registration': registration,
                           'event_domains': domains})
    return {'callback_configured': configured, 'sources': result}


@router.get('/{connection_id}/catalog')
async def connection_source_catalog(connection_id: str,
        user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    """Per-connection catalog keyed by explicit source event domain."""
    from core.workflow_endpoints import _caller_scope
    factory = _database_factory()
    with factory() as db:
        actor = _managed_actor(db, user)
        identity = _caller_scope(actor)
        row = db.query(UserConnection.id, UserConnection.connection_name,
                       UserConnection.integration_id).filter(
            UserConnection.id == connection_id, UserConnection.user_id == str(actor.id),
            UserConnection.tenant_id == actor.tenant_id,
            UserConnection.workspace_id == actor.workspace_id,
            UserConnection.status == 'active').first()
        if row is None:
            raise HTTPException(404, detail={'code': 'SOURCE_CONNECTION_UNAVAILABLE'})
        try:
            catalog = source_domain_catalog(row.integration_id)
        except ValueError:
            raise HTTPException(400, detail={'code': 'SOURCE_NOT_SUPPORTED'}) from None
        domains = []
        for name, descriptor in catalog.items():
            domain = canonical_source_domain(row.integration_id, name)
            domains.append(dict(descriptor, selected_domain=domain,
                registration=_registration_view(db, factory, row.id, row.integration_id,
                                                domain, identity['tenant_id'])))
    return {'connection_id': row.id, 'name': row.connection_name,
            'source': row.integration_id, 'domains': domains}


class EnrollmentRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    # Omitted retains the historical default mail registration. ``mail`` is an
    # explicit alias for that same legacy target; ``calendar`` selects the
    # second adapter without changing this connection's integration id.
    domain: Optional[str] = None


@router.post('/{connection_id}/enroll')
async def enroll_event_source(connection_id: str, body: Optional[EnrollmentRequest] = Body(None),
        user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    factory = _database_factory()
    base = _public_base()
    with factory() as db:
        actor = _managed_actor(db, user)
        row = db.query(UserConnection.integration_id).filter(UserConnection.id == connection_id,
            UserConnection.user_id == str(actor.id), UserConnection.tenant_id == actor.tenant_id,
            UserConnection.workspace_id == actor.workspace_id, UserConnection.status == 'active').first()
        if row is None:
            raise HTTPException(404, detail={'code': 'SOURCE_CONNECTION_UNAVAILABLE'})
        source = row.integration_id
    try:
        domain = canonical_source_domain(source, body.domain if body is not None else None)
        adapter = _selected_adapter(source, domain)
    except ValueError:
        raise HTTPException(400, detail={'code': 'SOURCE_DOMAIN_UNSUPPORTED'}) from None
    # Callback URLs remain exactly the historical server-generated target; the
    # registration id alone selects the durable document in either domain.
    callback = base + '/api/v1/workflows/event-sources/' + quote(connection_id, safe='') + '/notifications'
    try:
        result = await enroll_source(actor_id=str(user.id), connection_id=connection_id,
            callback_base_url=callback, adapter=adapter, db_factory=factory, domain=domain)
    except registrations.SourceRegistrationError as exc:
        raise _source_error(exc) from None
    code = 200 if result['status'] in ('registered', 'already_applied') else (
        409 if result['status'] in ('not_applied', 'refused', 'operation_conflict') else 503)
    return JSONResponse(result, status_code=code)


class ContractUpgradeRequest(BaseModel):
    """Explicit from-now consent; the server alone chooses the cutoff."""
    model_config = ConfigDict(extra='forbid', strict=True)
    registration_id: str
    expected_contract_version: StrictInt
    acknowledge_history_gap: bool
    history_mode: Literal['from_now']

    @field_validator('registration_id')
    @classmethod
    def nonempty_identity(cls, value):
        if not value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError('A registration identity is required')
        return value

    @field_validator('expected_contract_version')
    @classmethod
    def legacy_only(cls, value):
        if value != 0:
            raise ValueError('Only the legacy contract can be upgraded')
        return value

    @field_validator('acknowledge_history_gap')
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError('Explicit history-gap acknowledgement is required')
        return value


class OwnershipVerificationRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    registration_id: str
    expected_contract_version: StrictInt

    @field_validator('registration_id')
    @classmethod
    def nonempty(cls,value):
        if not value.strip() or any(ord(c)<32 for c in value):raise ValueError('A registration identity is required')
        return value

    @field_validator('expected_contract_version')
    @classmethod
    def legacy_only(cls,value):
        if value!=0:raise ValueError('Only the legacy contract can be verified')
        return value


@router.post('/{connection_id}/verify-upgrade-ownership')
async def verify_upgrade_ownership(connection_id:str,body:OwnershipVerificationRequest,
        user:User=Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    from core.workflow_event_source_ownership import verify_legacy_ownership
    factory=_database_factory()
    with factory() as db:
        actor=_managed_actor(db,user)
        row=db.query(UserConnection.integration_id).filter(UserConnection.id==connection_id,
            UserConnection.user_id==str(actor.id),UserConnection.tenant_id==actor.tenant_id,
            UserConnection.workspace_id==actor.workspace_id,UserConnection.status=='active').first()
        if row is None:raise HTTPException(404,detail={'code':'SOURCE_CONNECTION_UNAVAILABLE'})
        source=row.integration_id
    domain = _registration_domain_hint(factory, connection_id, source, body.registration_id)
    try:
        result=await verify_legacy_ownership(actor_id=str(user.id),connection_id=connection_id,
            adapter=_selected_adapter(source, domain),db_factory=factory,domain=domain,
            **body.model_dump())
    except registrations.SourceRegistrationError as exc:
        if exc.code=='SOURCE_OWNERSHIP_REFUTED':
            raise HTTPException(409,detail={'code':exc.code,'verification':{'effect':'none','status':'refuted'}}) from None
        raise _source_error(exc) from None
    except Exception:
        raise HTTPException(503,detail={'code':'SOURCE_OWNERSHIP_OUTCOME_UNVERIFIED',
            'registration_id':body.registration_id,'do_not_repeat':True,
            'verification':{'effect':'unknown','status':'unverified'}}) from None
    status=200 if result['status'] in ('ownership_verified','already_verified') else (409 if result['status']=='not_applied' else 503)
    return JSONResponse(result,status_code=status)


@router.post('/{connection_id}/upgrade')
async def upgrade_event_source(connection_id: str, body: ContractUpgradeRequest,
        user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    from core.workflow_event_source_upgrade import upgrade_source_contract
    factory=_database_factory()
    with factory() as db:
        actor=_managed_actor(db,user)
        row=db.query(UserConnection.integration_id).filter(UserConnection.id==connection_id,
            UserConnection.user_id==str(actor.id),UserConnection.tenant_id==actor.tenant_id,
            UserConnection.workspace_id==actor.workspace_id,UserConnection.status=='active').first()
        if row is None: raise HTTPException(404,detail={'code':'SOURCE_CONNECTION_UNAVAILABLE'})
        source=row.integration_id
    domain = _registration_domain_hint(factory, connection_id, source, body.registration_id)
    try:
        result=await upgrade_source_contract(actor_id=str(user.id),connection_id=connection_id,
            adapter=_selected_adapter(source, domain),db_factory=factory,domain=domain,
            **body.model_dump())
    except registrations.SourceRegistrationError as exc:
        raise _source_error(exc) from None
    except Exception:
        raise HTTPException(503,detail={'code':'SOURCE_UPGRADE_OUTCOME_UNVERIFIED',
            'registration_id':body.registration_id,'do_not_repeat':True,
            'verification':{'effect':'unknown','status':'unverified'}}) from None
    status=200 if result['status'] in ('registered','already_applied') else 503
    return JSONResponse(result,status_code=status)


class RecoveryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    registration_id: str
    expected_revision: int
    acknowledge_history_gap: bool


@router.post('/{connection_id}/recover')
async def recover_event_source(connection_id: str, body: RecoveryRequest,
        user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    from core.workflow_event_source_recovery import restart_source_recovery
    factory = _database_factory()
    with factory() as db:
        actor = _managed_actor(db, user)
        row = db.query(UserConnection.integration_id).filter(UserConnection.id == connection_id,
            UserConnection.user_id == str(actor.id), UserConnection.tenant_id == actor.tenant_id,
            UserConnection.workspace_id == actor.workspace_id, UserConnection.status == 'active').first()
        if row is None:
            raise HTTPException(404, detail={'code':'SOURCE_CONNECTION_UNAVAILABLE'})
        source = row.integration_id
    domain = _registration_domain_hint(factory, connection_id, source, body.registration_id)
    try:
        result = restart_source_recovery(actor_id=str(user.id),connection_id=connection_id,
            registration_id=body.registration_id, expected_revision=body.expected_revision,
            acknowledge_history_gap=body.acknowledge_history_gap, domain=domain,
            adapter=_selected_adapter(source, domain), db_factory=factory)
    except registrations.SourceRegistrationError as exc:
        if exc.code in ('SOURCE_RECOVERY_STALE','SOURCE_RECOVERY_NOT_AVAILABLE',
                        'SOURCE_RECOVERY_NOT_APPLIED','SOURCE_RECOVERY_REQUEST_INVALID'):
            raise HTTPException(409,detail={'code':exc.code,
                'verification':{'effect':'none','status':'refused'}}) from None
        raise _source_error(exc) from None
    return JSONResponse(result,status_code=503 if result['status']=='effect_unknown' else 200)


class TransportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    registration_id: str
    expected_generation: int
    acknowledge_history_gap: bool


@router.post('/{connection_id}/replace')
async def replace_event_source(connection_id: str, body: TransportRequest,
        user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    from core.workflow_event_source_transport import replace_source_transport
    factory = _database_factory()
    with factory() as db:
        actor = _managed_actor(db,user)
        row = db.query(UserConnection.integration_id).filter(UserConnection.id==connection_id,
            UserConnection.user_id==str(actor.id),UserConnection.tenant_id==actor.tenant_id,
            UserConnection.workspace_id==actor.workspace_id,UserConnection.status=='active').first()
        if row is None:
            raise HTTPException(404,detail={'code':'SOURCE_CONNECTION_UNAVAILABLE'})
        source=row.integration_id
    domain = _registration_domain_hint(factory, connection_id, source, body.registration_id)
    try:
        result = await replace_source_transport(actor_id=str(user.id),connection_id=connection_id,
            registration_id=body.registration_id,expected_generation=body.expected_generation,
            acknowledge_history_gap=body.acknowledge_history_gap,domain=domain,
            adapter=_selected_adapter(source, domain),db_factory=factory)
    except registrations.SourceRegistrationError as exc:
        if exc.code in ('SOURCE_TRANSPORT_REQUEST_INVALID','SOURCE_TRANSPORT_STALE','SOURCE_TRANSPORT_NOT_AVAILABLE'):
            raise HTTPException(409,detail={'code':exc.code,'verification':{'effect':'none','status':'refused'}}) from None
        raise _source_error(exc) from None
    status=200 if result['status'] in ('registered','already_applied') else 409 if result['effect']=='none' else 503
    return JSONResponse(result,status_code=status)


@router.post('/{connection_id}/notifications')
async def receive_source_notification(connection_id: str, request: Request,
        registration: Optional[str] = Query(None), validation_token: Optional[str] = Query(None, alias='validationToken')):
    factory = _database_factory()
    try:
        document = _read_registration(factory, connection_id, registration)
    except registrations.SourceRegistrationError as exc:
        raise _source_error(exc) from None
    domain = registrations.document_domain(document)
    if validation_token is not None:
        return PlainTextResponse(validation_token)
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, detail={'code': 'INVALID_SOURCE_NOTIFICATION'}) from None
    if not isinstance(payload, dict) or not isinstance(payload.get('value'), list):
        raise HTTPException(400, detail={'code': 'INVALID_SOURCE_NOTIFICATION'})
    adapter = _selected_adapter(document['source'], domain)
    admitted = duplicates = ignored = assignment_replies = 0
    lifecycle_received = lifecycle_duplicates = 0
    for item in payload['value']:
        if not isinstance(item, dict):
            raise HTTPException(400, detail={'code': 'INVALID_SOURCE_NOTIFICATION'})
        state = item.get('clientState')
        pending = document.get('pending_transport')
        if isinstance(pending,dict):
            plan = pending.get('intent',{}).get('plan_document',{})
            if registrations.receiver_state_matches(plan,state):
                from core.workflow_event_source_transport import replace_source_transport
                try:
                    recovered = await replace_source_transport(actor_id=document['identity']['user_id'],
                        connection_id=connection_id,registration_id=document['operation_id'],
                        expected_generation=pending['intent']['previous_generation'],acknowledge_history_gap=True,
                        adapter=adapter,domain=domain,db_factory=factory,
                        observed_subscription_id=item.get('subscriptionId'),observed_state=state)
                    if recovered['status'] not in ('registered','already_applied'):
                        raise ValueError()
                    document = registrations.read_delivery_registration(connection_id,registration,
                        domain=registrations.document_domain(document),db_factory=factory)
                except Exception:
                    raise HTTPException(503,detail={'code':'SOURCE_TRANSPORT_UNVERIFIED','do_not_repeat':True}) from None
        if 'pending_contract_upgrade' in document:
            from core.workflow_event_upgrade_attempts import effective
            intent=effective(document,document['pending_contract_upgrade']['intent'])
            if request.query_params.get('delivery')==intent['operation_id'] and registrations.receiver_state_matches(intent['plan_document'],state):
                from core.workflow_event_source_upgrade import reconcile_canonical_creation
                try:
                    recovered=await reconcile_canonical_creation(actor_id=document['identity']['user_id'],
                        connection_id=connection_id,registration_id=registration,adapter=adapter,
                        domain=domain,db_factory=factory,
                        observed_subscription_id=item.get('subscriptionId'),observed_state=state)
                    if recovered['status'] not in ('registered','already_applied'): raise ValueError()
                    document=registrations.read_delivery_registration(connection_id,registration,
                        domain=registrations.document_domain(document),db_factory=factory)
                except Exception:
                    raise HTTPException(503,detail={'code':'SOURCE_UPGRADE_PENDING','do_not_repeat':True}) from None
            else:
                if not registrations.receiver_state_matches(document,state):
                    raise HTTPException(401,detail={'code':'SOURCE_NOTIFICATION_REFUTED'})
                raise HTTPException(503,detail={'code':'SOURCE_UPGRADE_PENDING','do_not_repeat':True})
        if not registrations.receiver_state_matches(document, state):
            raise HTTPException(401, detail={'code': 'SOURCE_NOTIFICATION_REFUTED'})
        subscription_id = item.get('subscriptionId')
        if not isinstance(subscription_id, str) or not subscription_id:
            raise HTTPException(400, detail={'code': 'INVALID_SOURCE_NOTIFICATION'})
        if document.get('phase') != 'registered':
            try:
                recovered = await enroll_source(actor_id=document['identity']['user_id'], connection_id=connection_id,
                    callback_base_url=document['callback_base_url'], adapter=adapter, db_factory=factory,
                    observed_subscription_id=subscription_id, domain=domain)
                if recovered['status'] not in ('registered', 'already_applied'):
                    raise ValueError('enrollment is not verified')
                document = registrations.read_delivery_registration(connection_id, registration,
                    domain=domain, db_factory=factory)
            except Exception:
                raise HTTPException(503, detail={'code': 'SOURCE_ENROLLMENT_UNVERIFIED', 'do_not_repeat': True}) from None
        if subscription_id != document.get('provider_subscription_id'):
            raise HTTPException(401, detail={'code': 'SOURCE_NOTIFICATION_REFUTED'})
        if 'lifecycleEvent' in item:
            from core.workflow_event_source_lifecycle import record_source_lifecycle
            try:
                document, received = await record_source_lifecycle(document, item, adapter, factory)
            except registrations.SourceRegistrationError as exc:
                raise _source_error(exc) from None
            lifecycle_received += int(received)
            lifecycle_duplicates += int(not received)
            continue
        if item.get('changeType') != 'created':
            ignored += 1
            continue
        if not isinstance(item.get('resourceData'), dict):
            raise HTTPException(400, detail={'code': 'INVALID_SOURCE_NOTIFICATION'})
        identity = document['identity']
        private = await source_credentials(document, adapter, factory)
        if not isinstance(private, dict) or not private.get('access_token'):
            raise HTTPException(503, detail={'code': 'SOURCE_CREDENTIALS_UNAVAILABLE'})
        try:
            from core.workflow_event_source_binding import snapshot, claim
            with factory() as db:
                grant_snapshot = snapshot(db, identity['user_id'], connection_id, document['source'],
                                          expected_credentials=private, require_manage=False)
            def source_guard(db):
                claim(db, grant_snapshot)
                registrations.claim_delivery_registration(db, document)
            receipt = {'subscription_id': subscription_id}
            observed = await adapter.read(subscription_id, private)
            from core.workflow_event_source_enrollment import verify_source_subscription
            if verify_source_subscription(adapter, document, receipt, observed, factory) is not True:
                raise ValueError('provider subscription is unverified')
            if 'event_observation_version' in document:
                from core.workflow_event_observation import read_observation, store_observation
                reference = adapter.event_reference(item, document)
                observation_args = dict(document=document, **reference, guard=source_guard)
                with factory() as db:
                    observation = read_observation(db, **observation_args)
                if observation is None:
                    observed_event = await adapter.message_event(item, private, document=document)
                    if any(observed_event.get(k) != v for k, v in reference.items()):
                        raise ValueError('Provider event reference changed')
                    observation = store_observation(db_factory=factory, **observation_args,
                        payload=observed_event['payload'], occurred_at=adapter.event_occurred_at(observed_event))
                with factory() as db:
                    results = await admit_verified_observation(db, observation=observation,
                                                              observation_arguments=observation_args,
                                                              session_factory=factory)
            else:
                # Legacy plans/receipts keep their existing normalization. A
                # missing version cannot silently reinterpret old event proof.
                event = await adapter.message_event(item, private, document=document)
                # Legacy provider plans remain unchanged, but their verified
                # native deliveries still need an explicit occurrence for new
                # work. Existing receipts retain their original metadata.
                event['occurred_at'] = adapter.event_occurred_at(event).isoformat()
                with factory() as db:
                    results = await admit_verified_source_event(db, connection_id=connection_id,
                        source=document['source'], expected_identity=identity, source_guard=source_guard, **event)
        except (EventPayloadConflict, EventScopeConflict):
            raise HTTPException(409, detail={'code': 'SOURCE_EVENT_REFUTED', 'do_not_repeat': True}) from None
        except Exception:
            # A failed content read/commit is not an accepted delivery. Let the
            # provider retry; earlier receipts in the batch reconcile normally.
            raise HTTPException(503, detail={'code': 'SOURCE_EVENT_UNAVAILABLE'}) from None
        assignment_replies += sum(row['status'] == 'assignment_reply_accepted' for row in results)
        admitted += sum(row['status'] == 'admitted' for row in results)
        duplicates += sum(row['status'] == 'already_applied' for row in results)
        ignored += sum(row['status'] == 'ignored' for row in results)
    result = {'status': 'accepted', 'admitted': admitted, 'duplicates': duplicates, 'ignored': ignored}
    if assignment_replies:
        result['assignment_replies'] = assignment_replies
    if lifecycle_received or lifecycle_duplicates:
        result.update(lifecycle_received=lifecycle_received, lifecycle_duplicates=lifecycle_duplicates)
        return JSONResponse(result, status_code=202)
    return result
