"""One Outlook connection serves mail and calendar rules through the normal path.

Only the provider wire is synthetic. Authentication, enrollment registration,
callback verification, admission, the existing worker and the real workflow
engine all run against the isolated scratch SQLite world.
"""
import asyncio
import copy
import json
from datetime import datetime, timezone
from urllib.parse import urlsplit

import pytest

from core import workflow_event_source_routes as routes
from core import workflow_event_worker as worker
from core.execution_state_manager import ExecutionStateManager
from core.models import Notification, TenantSetting, WorkflowExecution
from core.workflow_engine import WorkflowEngine
from core.workflow_event_source_calendar_adapter import OutlookCalendarSourceAdapter
from tests.test_workflow_event_source_enrollment import enrollment_world  # noqa: F401 - fixture
from tests.test_workflow_event_source_registration import source_world  # noqa: F401 - fixture
from tests.test_workflow_event_reservation import event_db  # noqa: F401 - fixture
from tests.test_workflow_event_source_http import http_world  # noqa: F401 - fixture


def _rule(client, workflow_id, event_type, title, name=None):
    def node(identifier, kind, config):
        return {'id': identifier, 'type': kind, 'title': identifier,
                'description': 'Synthetic rule', 'position': {'x': 0, 'y': 0},
                'config': config, 'connections': []}
    response = client.post('/api/v1/workflows/workflows', json={
        'id': workflow_id, 'name': name or workflow_id, 'description': 'Synthetic rule',
        'version': '1', 'enabled': True, 'triggers': ['event'],
        'nodes': [
            node('source-trigger', 'trigger', {
                'service': 'outlook', 'action': event_type,
                'event_subscription': {'connection_id': 'connection', 'source': 'outlook',
                                       'event_type': event_type, 'enabled': True}}),
            node('notify', 'action', {
                'service': 'workflow_notification', 'action': 'notify_caller',
                'parameters': {'title': title,
                               'message': '${input.event.payload.subject}'}}),
        ],
        'connections': [{'id': 'edge', 'source': 'source-trigger',
                         'target': 'notify'}],
    })
    assert response.status_code == 200, response.text


def _drain(factory):
    async def run():
        engine = WorkflowEngine()
        engine.state_manager = ExecutionStateManager()
        with factory() as db:
            execution_ids = [row.execution_id for row in db.query(
                WorkflowExecution.execution_id).filter(
                    WorkflowExecution.status == 'PENDING').all()]
        for execution_id in execution_ids:
            state = await engine.state_manager.get_execution_state(execution_id)
            await worker.dispatch_preflight(
                execution_id, state,
                state['context']['_atom_event_admission']['workflow_snapshot'])
        assert await worker.process_pending_event_executions_once(engine=engine) == len(execution_ids)
        await asyncio.gather(*list(engine._background_tasks))
    asyncio.run(asyncio.wait_for(run(), timeout=30))


def install_calendar_wire(service, provider, original_wire):
    """Install the synthetic Graph wire shared by calendar acceptance paths."""
    subscriptions = {}

    async def wire(method, url, token, data=None, **options):
        assert token == 'synthetic'
        if method == 'GET' and url.endswith('/me?$select=id'):
            return {'status': 'success', 'data': {'id': 'mailbox-one'}}
        if method == 'GET' and url.endswith('/me/mailFolders/Inbox?$select=id'):
            return {'status': 'success', 'data': {'id': 'inbox-one'}}
        if method == 'GET' and url.endswith('/me/calendar?$select=id'):
            return {'status': 'success', 'data': {'id': 'calendar-one'}}
        if method == 'GET' and url.endswith('/calendars/calendar-one?$select=id'):
            return {'status': 'success', 'data': {'id': 'calendar-one'}}
        if method == 'POST' and url.endswith('/subscriptions'):
            resource = data['resource']
            subscription_id = ('calendar-subscription' if resource.endswith('/events')
                               else 'mail-subscription')
            # Graph documents clientState as write-only on reads.
            subscriptions[subscription_id] = dict(data, id=subscription_id,
                                                  clientState=None)
            provider['calls'].append(('POST', url, copy.deepcopy(data)))
            return {'status': 'success', 'data': copy.deepcopy(subscriptions[subscription_id])}
        if method == 'GET' and '/subscriptions/' in url:
            subscription_id = url.rsplit('/', 1)[-1]
            return {'status': 'success',
                    'data': copy.deepcopy(subscriptions[subscription_id])}
        if method == 'GET' and '/events/' in url:
            return {'status': 'success', 'data': {
                'id': 'event-one', 'subject': 'Synthetic calendar invoice',
                'createdDateTime': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
                'isCancelled': False, 'isAllDay': False, 'type': 'singleInstance',
                'start': {'dateTime': '2026-12-08T11:00:00Z', 'timeZone': 'UTC'},
                'end': {'dateTime': '2026-12-08T12:00:00Z', 'timeZone': 'UTC'},
                'bodyPreview': 'Synthetic calendar body',
            }}
        return await original_wire(method, url, token, data, **options)

    service._make_graph_request.side_effect = wire
    return subscriptions


@pytest.fixture
def calendar_source(http_world, monkeypatch):
    # Freeze a synthetic calendarView coverage window; the durable document
    # keeps exactly this binding for callbacks and later lease reads.
    _, _, provider, _, mail_adapter = http_world
    calendar_adapter = OutlookCalendarSourceAdapter(
        'outlook', service=mail_adapter.service,
        window=('2026-12-01T00:00:00Z', '2026-12-08T00:00:00Z'))
    monkeypatch.setattr(routes, 'source_adapter',
        lambda source, domain=None: calendar_adapter if domain == 'calendar' else mail_adapter)
    install_calendar_wire(mail_adapter.service, provider,
        mail_adapter.service._make_graph_request.side_effect)
    return calendar_adapter


def test_one_outlook_connection_delivers_mail_and_calendar_independently(http_world, calendar_source):
    client, factory, provider, principal, mail_adapter = http_world
    assert calendar_source.service is mail_adapter.service
    _rule(client, 'mail-rule', 'message.created', 'Mail rule ran')
    _rule(client, 'calendar-rule', 'calendar.event.created', 'Calendar rule ran')

    catalog = client.get('/api/v1/workflows/event-sources')
    assert catalog.status_code == 200
    source = catalog.json()['sources'][0]
    assert (source['connection_id'], source['source']) == ('connection', 'outlook')
    assert [item['selected_domain'] for item in source['event_domains']] == [None, 'calendar']
    assert source['registration'] is None

    focused = client.get('/api/v1/workflows/event-sources/connection/catalog')
    assert focused.status_code == 200, focused.text
    domains = {item['selected_domain']: item for item in focused.json()['domains']}
    assert set(domains) == {None, 'calendar'}
    assert [event['key'] for event in domains[None]['events']] == ['message.created']
    assert [event['key'] for event in domains['calendar']['events']] == [
        'calendar.event.created']

    default = client.post('/api/v1/workflows/event-sources/connection/enroll', json={})
    calendar = client.post('/api/v1/workflows/event-sources/connection/enroll',
                           json={'domain': 'calendar'})
    assert default.status_code == calendar.status_code == 200, (default.text, calendar.text)
    assert default.json()['operation_id'] != calendar.json()['operation_id']
    assert 'domain' not in default.json()
    assert calendar.json()['domain'] == 'calendar'

    posts = [call[2] for call in provider['calls'] if call[0] == 'POST']
    assert len(posts) == 2
    by_resource = {item['resource']: item for item in posts}
    mail_post = by_resource['/users/mailbox-one/mailFolders/inbox-one/messages']
    calendar_post = by_resource['/users/mailbox-one/events']
    # Existing callback URL shape is preserved for both domains; the durable
    # registration id is the only selector.
    for item in (mail_post, calendar_post):
        parsed = urlsplit(item['notificationUrl'])
        assert parsed.path == '/api/v1/workflows/event-sources/connection/notifications'
        assert 'registration=' in parsed.query and 'domain=' not in parsed.query
    mail_callback = (urlsplit(mail_post['notificationUrl']).path + '?'
                     + urlsplit(mail_post['notificationUrl']).query)
    calendar_callback = (urlsplit(calendar_post['notificationUrl']).path + '?'
                         + urlsplit(calendar_post['notificationUrl']).query)

    with factory() as db:
        assert db.query(TenantSetting).count() == 2
        stored = {json_domain(row): row for row in db.query(TenantSetting).all()}
        assert set(stored) == {None, 'calendar'}
    refreshed = client.get('/api/v1/workflows/event-sources').json()['sources']
    assert len({row['connection_id'] for row in refreshed}) == 1
    domains = {item['selected_domain']: item for item in refreshed[0]['event_domains']}
    assert domains[None]['registration']['phase'] == 'registered'
    assert domains['calendar']['registration']['phase'] == 'registered'
    # Calendar-view delta is observation coverage only; missed creations are
    # never reported as recovered by the mail catch-up contract.
    assert domains['calendar']['registration']['recovery_status'] == 'coverage_only'
    assert domains['calendar']['registration']['recovery_creation_coverage'] is False

    mail_item = {'subscriptionId': 'mail-subscription',
                 'clientState': mail_post['clientState'], 'changeType': 'created',
                 'resourceData': {'id': 'message-one'}}
    calendar_item = {'subscriptionId': 'calendar-subscription',
                     'clientState': calendar_post['clientState'], 'changeType': 'created',
                     'resourceData': {'id': 'event-one',
                                      '@odata.type': '#microsoft.graph.event'}}

    # Signed-in callbacks are not required; the original receiver state is.
    principal['signed_in'] = False
    first = client.post(mail_callback, json={'value': [mail_item]})
    assert first.status_code == 200 and first.json()['admitted'] == 1, first.text
    _drain(factory)
    with factory() as db:
        mail_only = db.query(WorkflowExecution).all()
        assert [(row.workflow_id, row.status) for row in mail_only] == [
            ('mail-rule', 'COMPLETED')]
        assert [row.title for row in db.query(Notification).all()] == ['Mail rule ran']

    second = client.post(calendar_callback, json={'value': [calendar_item]})
    assert second.status_code == 200 and second.json()['admitted'] == 1, second.text
    _drain(factory)
    with factory() as db:
        executions = db.query(WorkflowExecution).all()
        assert sorted(row.workflow_id for row in executions) == [
            'calendar-rule', 'mail-rule']
        assert {row.status for row in executions} == {'COMPLETED'}
        assert sorted(row.title for row in db.query(Notification).all()) == [
            'Calendar rule ran', 'Mail rule ran']

    # Replaying either provider callback reconciles its original receipt and
    # must not execute the sibling rule or add another effect.
    for callback, item in ((mail_callback, mail_item),
                           (calendar_callback, calendar_item)):
        replay = client.post(callback, json={'value': [item]})
        assert replay.status_code == 200, replay.text
        assert replay.json()['admitted'] == 0 and replay.json()['duplicates'] == 1
    _drain(factory)
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 2
        assert db.query(Notification).count() == 2
        assert sum(call[0] == 'POST' for call in provider['calls']) == 2


def test_lease_maintenance_selects_each_durable_domain(http_world, monkeypatch):
    client, factory, provider, principal, mail_adapter = http_world
    calendar_adapter = OutlookCalendarSourceAdapter(
        'outlook', service=mail_adapter.service,
        window=('2026-12-01T00:00:00Z', '2026-12-08T00:00:00Z'))
    monkeypatch.setattr(routes, 'source_adapter',
        lambda source, domain=None: calendar_adapter if domain == 'calendar' else mail_adapter)
    subscriptions = {}

    async def wire(method, url, token, data=None, **options):
        if url.endswith('/me?$select=id'):
            return {'status': 'success', 'data': {'id': 'mailbox-one'}}
        if url.endswith('/me/mailFolders/Inbox?$select=id'):
            return {'status': 'success', 'data': {'id': 'inbox-one'}}
        if url.endswith('/me/calendar?$select=id'):
            return {'status': 'success', 'data': {'id': 'calendar-one'}}
        if url.endswith('/calendars/calendar-one?$select=id'):
            return {'status': 'success', 'data': {'id': 'calendar-one'}}
        if method == 'POST':
            subscription_id = ('calendar-subscription' if data['resource'].endswith('/events')
                               else 'mail-subscription')
            subscriptions[subscription_id] = dict(data, id=subscription_id, clientState=None)
            return {'status': 'success', 'data': subscriptions[subscription_id]}
        if method == 'GET' and '/subscriptions/' in url:
            return {'status': 'success',
                    'data': subscriptions[url.rsplit('/', 1)[-1]]}
        raise AssertionError((method, url))

    mail_adapter.service._make_graph_request.side_effect = wire
    assert client.post('/api/v1/workflows/event-sources/connection/enroll',
                       json={}).status_code == 200
    assert client.post('/api/v1/workflows/event-sources/connection/enroll',
                       json={'domain': 'calendar'}).status_code == 200

    selected, domains = [], []

    def adapter_factory(source, domain=None):
        selected.append((source, domain))
        return object()

    async def upgrade(connection_id, registration_id, adapter, *, db_factory, domain=None):
        domains.append(('upgrade', domain)); return {'pending': False}
    async def transport(connection_id, registration_id, adapter, *, db_factory, domain=None):
        domains.append(('transport', domain))
    async def renewal(connection_id, registration_id, adapter, *, db_factory, domain=None):
        domains.append(('renewal', domain))
    async def catchup(connection_id, registration_id, adapter, *, db_factory, domain=None):
        domains.append(('catchup', domain))

    monkeypatch.setattr('core.workflow_event_source_upgrade.resume_source_upgrade_once', upgrade)
    monkeypatch.setattr('core.workflow_event_source_transport.resume_source_transport_once', transport)
    monkeypatch.setattr('core.workflow_event_source_renewal.renew_source', renewal)
    monkeypatch.setattr('core.workflow_event_source_catchup.catchup_source_once', catchup)
    result = asyncio.run(worker.maintain_source_leases_once(
        db_factory=factory, adapter_factory=adapter_factory))
    assert result == {'scanned': 2, 'attempted': 2, 'after_id': None}
    assert set(selected) == {('outlook', None), ('outlook', 'calendar')}
    assert set(domains) == {
        (stage, domain) for stage in ('upgrade', 'transport', 'renewal', 'catchup')
        for domain in (None, 'calendar')}


def test_unavailable_direct_lookups_keep_the_typed_error(http_world, monkeypatch):
    """An unknown registration id must fail with the typed unavailable error.

    Regression: the default lookup's failure has to survive the explicit-domain
    loop, which raises its own exceptions. If it were instead bound as an except
    target, Python would clear the name and an all-unavailable read would turn
    into a 500 instead of the historical typed 503. Provenance is synthetic;
    both direct lookups still run against the isolated scratch world.
    """
    client, factory, provider, principal, mail_adapter = http_world
    real = routes.registrations.read_delivery_registration
    attempted = []

    def lookup(connection_id, registration_id, *, domain=None, db_factory=None):
        attempted.append(domain)
        return real(connection_id, registration_id, domain=domain, db_factory=db_factory)

    monkeypatch.setattr(routes.registrations, 'read_delivery_registration', lookup)
    with pytest.raises(routes.registrations.SourceRegistrationError) as raised:
        routes._read_registration(factory, 'connection', 'unknown-registration')
    assert raised.value.code == 'SOURCE_REGISTRATION_UNAVAILABLE'
    # The default key first, then each catalogued non-default domain; here both
    # direct lookups return unavailable.
    assert attempted == [None, 'calendar']

    response = client.post(
        '/api/v1/workflows/event-sources/connection/notifications'
        '?registration=unknown-registration', json={'value': []})
    assert response.status_code == 503, response.text
    assert response.json()['detail']['code'] == 'SOURCE_REGISTRATION_UNAVAILABLE'


def test_non_object_candidate_documents_are_unavailable_hints(http_world, monkeypatch):
    """Valid JSON can decode to a list, scalar or null; that is no hint.

    Regression: the candidate lookup used to call ``.get`` on every decoded
    value, so an ``[]`` row raised AttributeError. Non-object rows must behave
    as unavailable while each catalogued domain is still read by its own exact
    scoped key, and recovery keeps its one verified document read.
    """
    client, factory, provider, principal, mail_adapter = http_world
    enrolled = client.post('/api/v1/workflows/event-sources/connection/enroll', json={})
    assert enrolled.status_code == 200, enrolled.text
    registration_id = enrolled.json()['operation_id']
    default_key = routes.registrations._key('connection', 'outlook')
    calendar_key = routes.registrations._key('connection', 'outlook', 'calendar')
    reads = []
    real = routes.registrations.read_delivery_registration

    def counted(*args, **kwargs):
        reads.append(kwargs.get('domain'))
        return real(*args, **kwargs)

    monkeypatch.setattr(routes.registrations, 'read_delivery_registration', counted)

    def hint(identifier):
        return routes._registration_domain_hint(factory, 'connection', 'outlook', identifier)

    # The default-domain match remains the legacy call shape.
    assert hint(registration_id) is None
    for shape in ('[]', '"scalar"', 'null', '7', 'true'):
        with factory() as db:
            row = db.query(TenantSetting).filter(TenantSetting.setting_key == default_key).one()
            row.setting_value = shape
            db.commit()
        assert hint(registration_id) is None
    # Non-object is unavailable, not terminal: the next directly scoped
    # catalogued key is still inspected.
    with factory() as db:
        db.add(TenantSetting(tenant_id='tenant', setting_key=calendar_key,
                             setting_value=json.dumps({'operation_id': 'calendar-registration'})))
        db.commit()
    assert hint('calendar-registration') == 'calendar'
    assert reads == []

    # The normal recovery action still performs exactly one verified read and
    # reports the typed unreadable document instead of a 500.
    response = client.post('/api/v1/workflows/event-sources/connection/recover', json={
        'registration_id': registration_id, 'expected_revision': 99,
        'acknowledge_history_gap': True})
    assert response.status_code == 503, response.text
    assert response.json()['detail']['code'] == 'SOURCE_REGISTRATION_UNREADABLE'
    assert reads == [None]


def json_domain(row):
    import json
    return json.loads(row.setting_value).get('domain')
