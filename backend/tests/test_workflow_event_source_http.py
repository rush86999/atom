"""Controlled public setup/callback -> real workflow -> durable in-app effect.

Authenticated principal lookup and provider HTTP are doubled. The permission
checker, User/connection rows, source lifecycle, admission, worker, graph engine
and notification service are production implementations on scratch SQLite.
"""
import asyncio
import json
from datetime import datetime, timezone
from urllib.parse import urlsplit
from unittest.mock import AsyncMock
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from core import workflow_endpoints as workflows
from core import workflow_event_source_routes as routes
from core import security_dependencies
from core.security.middleware import CSRFProtectionMiddleware
from core import workflow_event_worker as worker
from core.models import User, UserConnection, Tenant, Workspace, Notification, WorkflowExecution, TenantSetting
from core.execution_state_manager import ExecutionStateManager
from core.workflow_engine import WorkflowEngine
from integrations.outlook_service import OutlookService
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


@pytest.fixture
def http_world(enrollment_world, monkeypatch, tmp_path):
    factory, params, args, provider = enrollment_world
    with factory() as db:
        db.add(Tenant(id='tenant', name='Synthetic', subdomain='synthetic', edition='personal', is_active=True))
        db.add(Workspace(id='workspace', name='Synthetic', tenant_id='tenant', status='active'))
        db.commit()
    monkeypatch.setattr(routes, '_database_factory', lambda: factory)
    monkeypatch.setattr(routes, 'source_adapter', lambda source: args['adapter'])
    monkeypatch.setattr(worker, '_open_db', factory)
    monkeypatch.setattr('core.workflow_engine.get_db_session', factory)
    monkeypatch.setattr('core.database.SessionLocal', factory)
    monkeypatch.setattr('core.workflow_engine.get_connection_manager', lambda: AsyncMock())
    monkeypatch.setattr('core.workflow_engine.notifier', AsyncMock())
    monkeypatch.setenv('ATOM_PUBLIC_WEBHOOK_BASE_URL', 'https://example.invalid')
    catalog = tmp_path / 'http-workflows.json'
    monkeypatch.setattr(workflows, 'WORKFLOWS_FILE', str(catalog))
    # Real native adapter, with only the Graph HTTP wire replaced.
    service = args['adapter'].service
    original = service._make_graph_request.side_effect
    provider['subject'] = 'invoice'
    provider['content_unavailable'] = False
    provider['after_content'] = None
    async def wire(method, url, token, data=None, **request_options):
        assert token == provider.get('expected_token', 'synthetic')
        if '/me/messages/' in url or '/users/mailbox-one/messages/' in url:
            provider['calls'].append((method, url, None))
            if provider['after_content'] is not None:
                provider['after_content']()
            if provider['content_unavailable']:
                return {'status': 'error', 'code': 503}
            if request_options.get('prefer_text_body'):
                assert request_options.get('prefer_immutable_id') is True
                assert url.endswith('?$select=id,changeKey,uniqueBody')
                return {'status': 'success', 'data': {
                    'id': provider['message_id'],
                    'changeKey': provider.get('reply_version', 'original-version'),
                    'uniqueBody': {'contentType': 'text', 'content': provider['content']},
                }}
            return {'status': 'success', 'data': {
                'id': provider.get('message_id', 'message-one'), 'subject': provider['subject'],
                'changeKey': 'original-version',
                'from': {'emailAddress': {'address': provider.get('sender', 'source@example.invalid')}},
                'body': provider.get('message_body', {'contentType': 'text', 'content': 'Synthetic source text'}),
                'receivedDateTime': provider.setdefault('received_at', datetime.now(timezone.utc).isoformat()),
                'user_id': 'forged-recipient', 'workspace_id': 'foreign', 'isRead': False}}
        return await original(method, url, token, data, **request_options)
    service._make_graph_request.side_effect = wire
    principal = {'signed_in': True}
    def signed_in():
        if not principal['signed_in']:
            raise HTTPException(401, 'Authentication required')
        with factory() as db:
            return db.get(User, 'owner')
    app = FastAPI()
    app.add_middleware(CSRFProtectionMiddleware)
    app.include_router(workflows.router, prefix='/api/v1/workflows')
    app.dependency_overrides[security_dependencies.get_current_user] = signed_in
    # Existing create/save route DB metadata lookup uses the same scratch world.
    def database():
        with factory() as db:
            yield db
    app.dependency_overrides[workflows.get_db] = database
    with TestClient(app) as client:
        yield client, factory, provider, principal, args['adapter']


def setup_source(client, provider):
    response = client.post('/api/v1/workflows/event-sources/connection/enroll', json={})
    assert response.status_code == 200, response.text
    result = response.json()
    created = next(call[2] for call in provider['calls'] if call[0] == 'POST')
    callback = urlsplit(created['notificationUrl'])
    item = {'subscriptionId': 'provider-subscription', 'clientState': created['clientState'],
            'changeType': 'created', 'resource': 'untrusted-resource-path-is-not-used',
            'resourceData': {'id': 'message-one'}}
    return result, callback.path + '?' + callback.query, item


def save_rule(client, *, condition="${input.event.payload.subject} == 'invoice'"):
    def node(identifier, kind, config):
        return {'id': identifier, 'type': kind, 'title': identifier, 'description': 'Saved rule',
                'position': {'x': 0, 'y': 0}, 'config': config, 'connections': []}
    result = client.post('/api/v1/workflows/workflows', json={
        'id': 'mail-rule', 'name': 'Mail source rule', 'description': 'Notify caller for selected source content',
        'version': '1', 'enabled': True, 'triggers': ['event'],
        'nodes': [node('source-trigger', 'trigger', {'service': 'outlook', 'action': 'message.created',
                    'event_subscription': {'connection_id': 'connection', 'source': 'outlook',
                        'event_type': 'message.created', 'enabled': True}}),
                  node('notify', 'action', {'service': 'workflow_notification', 'action': 'notify_caller',
                    'parameters': {'title': 'Selected mail', 'message': '${input.event.payload.subject}',
                                   'user_id': 'forged-recipient', 'workspace_id': 'foreign'}})],
        'connections': [{'id': 'edge', 'source': 'source-trigger', 'target': 'notify',
                         'condition': condition}]})
    assert result.status_code == 200, result.text


def test_public_setup_callback_real_worker_and_real_notification_once(http_world):
    client, factory, provider, principal, adapter = http_world
    catalog = client.get('/api/v1/workflows/event-sources')
    assert catalog.status_code == 200
    assert catalog.json()['sources'][0]['connection_id'] == 'connection'
    setup, callback, item = setup_source(client, provider)
    save_rule(client)
    # Provider callbacks are anonymous; the registered receiver state is their proof.
    principal['signed_in'] = False
    first = client.post(callback, json={'value': [item]})
    assert first.status_code == 200 and first.json()['admitted'] == 1, first.text
    duplicate = client.post(callback, json={'value': [item]})
    assert duplicate.status_code == 200 and duplicate.json()['duplicates'] == 1, duplicate.text
    async def drain():
        engine = WorkflowEngine()
        engine.state_manager = ExecutionStateManager()
        with factory() as db:
            execution_id = db.query(WorkflowExecution.execution_id).scalar()
        state = await engine.state_manager.get_execution_state(execution_id)
        await worker.dispatch_preflight(execution_id, state, state['context']['_atom_event_admission']['workflow_snapshot'])
        assert await worker.process_pending_event_executions_once(engine=engine) == 1
        await asyncio.gather(*list(engine._background_tasks))
    asyncio.run(asyncio.wait_for(drain(), timeout=30))
    with factory() as db:
        execution = db.query(WorkflowExecution).one()
        assert execution.status == 'COMPLETED', execution.error
        notification = db.query(Notification).one()
        assert (notification.user_id, notification.tenant_id, notification.workspace_id) == ('owner', 'tenant', 'workspace')
        assert notification.title == 'Selected mail' and notification.message == 'invoice'
        assert db.query(WorkflowExecution).count() == 1
    assert sum(call[0] == 'POST' for call in provider['calls']) == 1
    assert 'receiver_state' not in str(setup) and item['clientState'] not in str(setup)


@pytest.mark.parametrize('case', ['bad_state', 'wrong_subscription', 'wrong_registration'])
def test_unverified_callback_has_no_event_or_content_fetch(http_world, case):
    client, factory, provider, principal, adapter = http_world
    setup, callback, item = setup_source(client, provider)
    save_rule(client)
    if case == 'bad_state': item['clientState'] = 'different-state'
    elif case == 'wrong_subscription': item['subscriptionId'] = 'other-subscription'
    else: callback = callback.replace(setup['operation_id'], 'other-registration')
    before = len(provider['calls'])
    result = client.post(callback, json={'value': [item]})
    assert result.status_code in (401, 503), result.text
    assert len(provider['calls']) == before
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 0 and db.query(Notification).count() == 0


def test_content_failure_is_retriable_not_a_false_accepted_delivery(http_world):
    client, factory, provider, principal, adapter = http_world
    setup, callback, item = setup_source(client, provider)
    save_rule(client)
    provider['content_unavailable'] = True
    assert client.post(callback, json={'value': [item]}).status_code == 503
    with factory() as db: assert db.query(WorkflowExecution).count() == 0
    provider['content_unavailable'] = False
    result = client.post(callback, json={'value': [item]})
    assert result.status_code == 200 and result.json()['admitted'] == 1


def test_role_and_forged_setup_body_do_not_enroll(http_world):
    client, factory, provider, principal, adapter = http_world
    assert client.post('/api/v1/workflows/event-sources/connection/enroll',
                       json={'callback_base_url': 'https://elsewhere.invalid', 'actor_id': 'other'}).status_code == 422
    with factory() as db:
        db.get(User, 'owner').role = 'member'
        db.commit()
    assert client.post('/api/v1/workflows/event-sources/connection/enroll', json={}).status_code == 403
    assert provider['calls'] == []
    with factory() as db: assert db.query(TenantSetting).count() == 0


def test_missing_callback_configuration_has_no_setup_effect(http_world, monkeypatch):
    client, factory, provider, principal, adapter = http_world
    monkeypatch.delenv('ATOM_PUBLIC_WEBHOOK_BASE_URL', raising=False)
    monkeypatch.delenv('ATOM_GRAPH_WEBHOOK_BASE_URL', raising=False)
    assert client.post('/api/v1/workflows/event-sources/connection/enroll', json={}).status_code == 503
    assert provider['calls'] == []
    with factory() as db: assert db.query(TenantSetting).count() == 0


def test_verified_callback_reconciles_lost_enrollment_without_second_create(http_world):
    client, factory, provider, principal, adapter = http_world
    provider['mode'] = 'timeout'
    result = client.post('/api/v1/workflows/event-sources/connection/enroll', json={})
    assert result.status_code == 503 and result.json()['status'] == 'effect_unknown'
    created = next(call[2] for call in provider['calls'] if call[0] == 'POST')
    callback = urlsplit(created['notificationUrl'])
    save_rule(client)
    recovered = client.post(callback.path + '?' + callback.query, json={'value': [{
        'subscriptionId': 'provider-subscription', 'clientState': created['clientState'],
        'changeType': 'created', 'resourceData': {'id': 'message-one'}}]})
    assert recovered.status_code == 200 and recovered.json()['admitted'] == 1, recovered.text
    assert sum(call[0] == 'POST' for call in provider['calls']) == 1


@pytest.mark.parametrize('change', ['disable_owner', 'transfer_connection'])
def test_authority_change_during_content_fetch_cannot_admit(http_world, change):
    client, factory, provider, principal, adapter = http_world
    setup, callback, item = setup_source(client, provider)
    save_rule(client)
    def change_authority():
        with factory() as db:
            if change == 'disable_owner':
                db.get(User, 'owner').is_active = False
            else:
                db.get(UserConnection, 'connection').workspace_id = 'peer-workspace'
            db.commit()
    provider['after_content'] = change_authority
    response = client.post(callback, json={'value': [item]})
    assert response.status_code in (403, 503), response.text
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 0
        assert db.query(Notification).count() == 0
        if change == 'disable_owner':
            assert db.get(User, 'owner').is_active is False
        else:
            assert db.get(UserConnection, 'connection').workspace_id == 'peer-workspace'


def test_registered_provider_validation_handshake(http_world, monkeypatch):
    client, factory, provider, principal, adapter = http_world
    setup, callback, item = setup_source(client, provider)
    principal['signed_in'] = False
    for key in ('PYTEST_CURRENT_TEST', 'PYTEST_VERSION'):
        monkeypatch.delenv(key, raising=False)

    # Setup still needs browser/API authorization, even for the same connection.
    enroll = client.post('/api/v1/workflows/event-sources/connection/enroll', json={})
    assert enroll.status_code == 403
    assert enroll.json()['error']['type'] == 'csrf_token_invalid'

    unknown = client.post(
        '/api/v1/workflows/event-sources/unknown/notifications?validationToken=synthetic-handshake'
    )
    assert unknown.status_code == 404
    assert unknown.json().get('detail', {}).get('code') == 'SOURCE_CONNECTION_UNAVAILABLE'

    wrong_state = dict(item, clientState='synthetic-wrong-state')
    rejected = client.post(callback, json={'value': [wrong_state]})
    assert rejected.status_code == 401

    response = client.post(callback + '&validationToken=synthetic-handshake')
    assert response.status_code == 200 and response.text == 'synthetic-handshake'
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 0


def test_malformed_server_callback_configuration_is_unavailable(http_world, monkeypatch):
    client, factory, provider, principal, adapter = http_world
    monkeypatch.setenv('ATOM_PUBLIC_WEBHOOK_BASE_URL', 'https://[broken')
    assert client.get('/api/v1/workflows/event-sources').json()['callback_configured'] is False
    assert client.post('/api/v1/workflows/event-sources/connection/enroll', json={}).status_code == 503
    assert provider['calls'] == []


def test_expired_callback_grant_refreshes_once_then_admits_original_source(http_world, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import httpx
    from core.oauth_handler import OAuthConfig, PROVIDER_CONFIGS
    from core.connection_service import ConnectionService
    from core.models import TaskOperationRecord
    client, factory, provider, principal, adapter = http_world
    setup, callback, item = setup_source(client, provider)
    save_rule(client)
    for key in ('CLIENT_ID', 'CLIENT_SECRET', 'REDIRECT_URI'):
        monkeypatch.setenv('TEST_SOURCE_REFRESH_' + key, 'synthetic-client-config')
    config = OAuthConfig(client_id_env='TEST_SOURCE_REFRESH_CLIENT_ID', client_secret_env='TEST_SOURCE_REFRESH_CLIENT_SECRET',
        redirect_uri_env='TEST_SOURCE_REFRESH_REDIRECT_URI', auth_url='https://provider.invalid/authorize',
        token_url='https://provider.invalid/token', scopes=[])
    monkeypatch.setitem(PROVIDER_CONFIGS, 'microsoft', config)
    refreshes = []
    async def post(wire, url, *, data, headers):
        assert url == 'https://provider.invalid/token' and data['refresh_token'] == 'synthetic-original-refresh'
        refreshes.append('refresh')
        return httpx.Response(200, json={'access_token': 'synthetic-refreshed-access',
            'refresh_token': 'synthetic-replacement-refresh', 'expires_in': 3600})
    monkeypatch.setattr(httpx.AsyncClient, 'post', post)
    with factory() as db:
        row = db.get(UserConnection, 'connection')
        row.credentials = ConnectionService()._encrypt({'access_token': 'synthetic', 'refresh_token': 'synthetic-original-refresh'})
        row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    provider['expected_token'] = 'synthetic-refreshed-access'
    first = client.post(callback, json={'value': [item]})
    assert first.status_code == 200 and first.json()['admitted'] == 1, first.text
    retry = client.post(callback, json={'value': [item]})
    assert retry.status_code == 200 and retry.json()['duplicates'] == 1, retry.text
    assert refreshes == ['refresh']
    assert sum(call[0] == 'POST' for call in provider['calls']) == 1
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 1
        assert db.query(TaskOperationRecord).count() == 2
        assert all(row.status == 'succeeded' for row in db.query(TaskOperationRecord).all())
        assert ConnectionService()._decrypt(db.get(UserConnection, 'connection').credentials)['access_token'] == 'synthetic-refreshed-access'


@pytest.mark.parametrize('missing', ['refresh', 'configuration'])
def test_still_valid_grant_without_refresh_material_keeps_delivering(http_world, monkeypatch, missing):
    from datetime import datetime, timedelta, timezone
    client, factory, provider, principal, adapter = http_world
    setup, callback, item = setup_source(client, provider)
    save_rule(client)
    with factory() as db:
        row = db.get(UserConnection, 'connection')
        row.expires_at = datetime.now(timezone.utc) + timedelta(minutes=4)
        if missing == 'configuration':
            from core.connection_service import ConnectionService
            from core.oauth_handler import PROVIDER_CONFIGS
            row.credentials = ConnectionService()._encrypt({'access_token': 'synthetic', 'refresh_token': 'synthetic-refresh'})
            monkeypatch.setitem(PROVIDER_CONFIGS, 'microsoft', None)
        db.commit()
    response = client.post(callback, json={'value': [item]})
    assert response.status_code == 200 and response.json()['admitted'] == 1, response.text


@pytest.mark.parametrize('route', ['callback', 'replay'])
def test_private_credential_read_failure_is_safe_unavailability(http_world, monkeypatch, caplog, route):
    from core.connection_service import ConnectionService
    client, factory, provider, principal, adapter = http_world
    setup, callback, item = setup_source(client, provider)
    save_rule(client)
    async def unavailable(*args, **kwargs):
        raise RuntimeError('synthetic-private-storage-detail')
    monkeypatch.setattr(ConnectionService, 'ensure_scoped_connection_credentials', unavailable)
    if route == 'callback':
        response = client.post(callback, json={'value': [item]})
    else:
        response = client.post('/api/v1/workflows/event-sources/connection/enroll', json={})
        assert response.json()['effect'] == 'committed'
        assert response.json()['operation_id'] == setup['operation_id']
    assert response.status_code == 503
    assert 'synthetic-private-storage-detail' not in response.text + caplog.text
    assert sum(call[0] == 'POST' for call in provider['calls']) == 1
    with factory() as db: assert db.query(WorkflowExecution).count() == 0


MANAGER = 'manager@example.invalid'


def install_forward_graph_wire(monkeypatch, expected_token):
    """Double only the isolated forward action's Graph transport.

    ``http_world`` already owns the source adapter's wire. The engine creates a
    separate ``OutlookService`` for the forward action, so this class-level
    seam observes that instance without touching the adapter.
    """
    calls = []

    async def wire(
        service,
        user_id,
        endpoint,
        method='GET',
        data=None,
        access_token=None,
        *,
        full_url=False,
        extra_headers=None,
        allow_redirects=True,
    ):
        assert method == 'POST', (method, endpoint)
        assert endpoint == '/me/messages/message-one/forward', endpoint
        assert user_id == 'owner', user_id
        assert access_token == expected_token, access_token
        assert data == {
            'toRecipients': [{'emailAddress': {'address': MANAGER}}],
        }, data
        assert full_url is False
        assert extra_headers is None
        assert allow_redirects is False
        calls.append({
            'service': service,
            'user_id': user_id,
            'endpoint': endpoint,
            'method': method,
            'access_token': access_token,
            'data': data,
        })
        # The real transport records the provider status on the instance;
        # forward_email interprets only that status.
        service.last_graph_status = 202
        service.last_transport_error = None
        return {'success': True}

    monkeypatch.setattr(OutlookService, '_make_graph_request', wire)
    return calls


def save_forward_rule(client, supplied_owner):
    """Save a real graph rule: invoice mail forwards to the manager."""
    def node(identifier, kind, config):
        return {'id': identifier, 'type': kind, 'title': identifier,
                'description': 'Synthetic forward rule',
                'position': {'x': 0, 'y': 0}, 'config': config,
                'connections': []}
    response = client.post('/api/v1/workflows/workflows', json={
        'id': 'invoice-forward-rule', 'name': 'Invoice forward rule',
        'description': 'Forward invoice mail to the designated manager',
        'version': '1', 'enabled': True, 'triggers': ['event'],
        'nodes': [
            node('source-trigger', 'trigger', {
                'service': 'outlook', 'action': 'message.created',
                'event_subscription': {
                    'connection_id': 'connection', 'source': 'outlook',
                    'event_type': 'message.created', 'enabled': True}}),
            node('forward', 'action', {
                'service': 'outlook', 'action': 'forward_email',
                'parameters': {
                    **({'user_id': supplied_owner} if supplied_owner else {}),
                    'message_id': '${input.event.payload.message_id}',
                    'to_recipients': [MANAGER]}}),
        ],
        'connections': [{'id': 'invoice-only', 'source': 'source-trigger',
                         'target': 'forward',
                         'condition': "${input.event.payload.subject} == 'invoice'"}],
    })
    assert response.status_code == 200, response.text


@pytest.mark.parametrize('supplied_owner', [None, 'different-synthetic-owner'])
def test_public_invoice_callback_forwards_once_and_other_topic_does_not(
        http_world, monkeypatch, supplied_owner):
    """Invoice topic forwards once; another topic and replay forward nothing."""
    client, factory, provider, principal, adapter = http_world
    _, callback, item = setup_source(client, provider)
    save_forward_rule(client, supplied_owner)
    expected_token = provider.get('expected_token', 'synthetic')
    calls = install_forward_graph_wire(monkeypatch, expected_token)
    provider['subject'] = 'invoice'
    provider['message_id'] = 'message-one'
    principal['signed_in'] = False

    def drain(expected):
        async def run():
            engine = WorkflowEngine()
            engine.state_manager = ExecutionStateManager()
            processed = await worker.process_pending_event_executions_once(
                engine=engine)
            await asyncio.gather(*list(engine._background_tasks))
            return processed
        assert asyncio.run(asyncio.wait_for(run(), timeout=30)) == expected

    first = client.post(callback, json={'value': [item]})
    assert first.status_code == 200 and first.json()['admitted'] == 1, first.text
    drain(1)
    assert len(calls) == 1, calls
    forward_call = calls[0]
    assert forward_call['service'] is not adapter.service
    assert forward_call['user_id'] == 'owner'
    assert forward_call['access_token'] == expected_token
    assert forward_call['method'] == 'POST'
    assert forward_call['endpoint'] == '/me/messages/message-one/forward'
    assert forward_call['data'] == {
        'toRecipients': [{'emailAddress': {'address': MANAGER}}]}

    with factory() as db:
        execution = db.query(WorkflowExecution).one()
        assert execution.status == 'COMPLETED', execution.error
        assert json.loads(execution.input_data)['event']['payload']['subject'] == 'invoice'
        steps = json.loads(execution.steps)
        trigger = steps['source-trigger']['output']
        assert trigger['execution_method'] == 'durable_event_admission'
        assert trigger['result']['payload']['subject'] == 'invoice'
        forward = steps['forward']['output']['result']
        assert forward['provider_accepted'] is True
        assert forward['outcome'] == 'provider_accepted'
        assert forward['effect_uncertain'] is False
        assert forward['result']['http_status'] == 202
        assert forward['result']['message_id'] == 'message-one'

    replay = client.post(callback, json={'value': [item]})
    assert replay.status_code == 200 and replay.json()['duplicates'] == 1, replay.text
    drain(0)
    assert len(calls) == 1
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 1

    # A real second delivery with a near-match topic is admitted but does not
    # satisfy the exact invoice-only edge, so the forward node never runs.
    provider['subject'] = 'invoice receipt'
    provider['message_id'] = 'message-two'
    other = dict(item, resourceData={'id': 'message-two'})
    second = client.post(callback, json={'value': [other]})
    assert second.status_code == 200 and second.json()['admitted'] == 1, second.text
    drain(1)
    assert len(calls) == 1, calls
    with factory() as db:
        rows = db.query(WorkflowExecution).all()
        assert len(rows) == 2
        assert sorted(row.status for row in rows) == ['COMPLETED', 'PARTIAL']
        partial = next(row for row in rows if row.status == 'PARTIAL')
        partial_steps = json.loads(partial.steps)
        assert 'forward' not in partial_steps
        assert partial_steps['source-trigger']['output']['result']['payload']['subject'] == 'invoice receipt'


def test_get_can_edit_is_derived_per_viewer_and_never_persisted(http_world):
    """List/single GETs expose read-only editability matching the save route."""
    client, factory, provider, principal, adapter = http_world
    save_rule(client)

    def stored_catalog():
        with open(workflows.WORKFLOWS_FILE, encoding='utf-8') as handle:
            return json.load(handle)

    listed = client.get('/api/v1/workflows/workflows')
    assert listed.status_code == 200, listed.text
    row = next(w for w in listed.json() if w['id'] == 'mail-rule')
    assert row['can_edit'] is True
    detail = client.get('/api/v1/workflows/workflows/mail-rule')
    assert detail.status_code == 200 and detail.json()['can_edit'] is True

    # The input/save contract cannot supply or echo the derived field.
    saved = client.put('/api/v1/workflows/workflows/mail-rule', json={
        'revision': detail.json()['revision'], 'can_edit': True,
        'name': 'Mail source rule'})
    assert saved.status_code == 200, saved.text
    assert 'can_edit' not in saved.json()
    assert all('can_edit' not in item for item in stored_catalog())

    # A current viewer without WORKFLOW_MANAGE sees the row as read-only.
    with factory() as db:
        owner = db.get(User, 'owner')
        original_role = getattr(owner.role, 'value', owner.role)
        owner.role = 'viewer'
        db.commit()
    listed = client.get('/api/v1/workflows/workflows')
    assert next(w for w in listed.json() if w['id'] == 'mail-rule')['can_edit'] is False
    assert client.get('/api/v1/workflows/workflows/mail-rule').json()['can_edit'] is False

    # Canonical generated rows remain read-only even for a managing actor.
    with factory() as db:
        db.get(User, 'owner').role = original_role
        db.commit()
    catalog = stored_catalog()
    for item in catalog:
        if item.get('id') == 'mail-rule':
            item['deployment'] = {
                'tenant_id': 'tenant', 'workspace_id': 'workspace',
                'canonical_workflow_id': 'mail-rule'}
    with open(workflows.WORKFLOWS_FILE, 'w', encoding='utf-8') as handle:
        json.dump(catalog, handle)
    listed = client.get('/api/v1/workflows/workflows')
    assert next(w for w in listed.json() if w['id'] == 'mail-rule')['can_edit'] is False
    detail = client.get('/api/v1/workflows/workflows/mail-rule')
    assert detail.status_code == 200 and detail.json()['can_edit'] is False
