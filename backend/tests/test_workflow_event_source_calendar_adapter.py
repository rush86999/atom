"""Synthetic provider contract tests for the calendar source-domain adapter.

No test reaches a live Graph endpoint, reads credentials, or writes the live
development database.  The real Microsoft365Service transport object is used
with its ``_make_graph_request`` replaced by an in-memory script.
"""
import asyncio
import copy
from datetime import datetime, timedelta, timezone
import hashlib
from urllib.parse import quote
import pytest

from core.workflow_event_source_adapters import (
    DeltaResetRequired,
    OutlookMailSourceAdapter,
    source_adapter,
    source_event_catalog,
)
from core.workflow_event_source_calendar_adapter import (
    OutlookCalendarSourceAdapter,
    _initial_url,
)
from integrations.microsoft365_service import Microsoft365Service


BASE = 'https://graph.microsoft.com/v1.0'
U = "user'id"
C = 'calendar/id'
START = '2026-12-01T00:00:00Z'
END = '2026-12-08T00:00:00Z'
B = {'user_id': U, 'calendar_id': C, 'start': START, 'end': END}
CREDS = {'access_token': 'synthetic-token'}
DEFAULT_CALLBACK = 'https://example.invalid/notifications'
T = _initial_url(B)
N = (BASE + '/users/' + quote(U, safe='') + '/calendars/' + quote(C, safe='')
     + '/calendarView/delta?$skiptoken=opaque%2Fvalue')
D = (BASE + '/users/' + quote(U, safe='') + '/calendars/' + quote(C, safe='')
     + '/calendarView/delta?$deltatoken=opaque%2Bvalue')


class G:
    """Minimal scripted Graph transport with call capture."""

    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    async def __call__(self, method, url, token, *args, **kwargs):
        self.calls.append((method, url, token, args, kwargs))
        return self.responses.pop(0)


def make(responses):
    service = Microsoft365Service(config={})
    service._make_graph_request = G(responses)
    return service, service._make_graph_request


def ids():
    return [{'status': 'success', 'data': {'id': U}},
            {'status': 'success', 'data': {'id': C}}]


def document(**overrides):
    value = {'prepared_at': datetime.now(timezone.utc).isoformat(),
             'callback_url': DEFAULT_CALLBACK,
             'provider_binding': dict(B),
             'source_options': {'event_id_type': 'immutable'},
             'lifecycle_events': ['reauthorizationRequired', 'missed',
                                  'subscriptionRemoved']}
    value.update(overrides)
    return value


def created(event_id='event-1'):
    return {'changeType': 'created', 'resourceData': {'id': event_id}}


def observed(document_value, expiry=None):
    plan = OutlookCalendarSourceAdapter(service=object()).material(document_value)
    return {'id': 'subscription-1', 'resource': plan['resource'],
            'changeType': plan['change_type'],
            'notificationUrl': plan['callback_url'],
            'lifecycleNotificationUrl': plan.get('lifecycle_callback_url'),
            'expirationDateTime': expiry or plan['expires_at'],
            'clientState': None}


def page(service, cursor=None, **kwargs):
    return asyncio.run(OutlookCalendarSourceAdapter(service=service)
                       .read_delta_page(B, CREDS, cursor, **kwargs))


def event_row(**overrides):
    value = {'id': 'event-1', 'subject': 'Synthetic event',
             'bodyPreview': 'Synthetic body',
             'start': {'dateTime': '2026-12-02T10:00:00.0000000', 'timeZone': 'UTC'},
             'end': {'dateTime': '2026-12-02T11:00:00.0000000', 'timeZone': 'UTC'},
             'isAllDay': False, 'isCancelled': False, 'type': 'singleInstance',
             'organizer': {'emailAddress': {'name': 'Synthetic', 'address': 'synthetic@example.invalid'}},
             'attendees': [], 'webLink': 'https://example.invalid/event',
             'createdDateTime': '2026-12-01T09:00:00Z',
             'lastModifiedDateTime': '2026-12-01T09:00:00Z'}
    value.update(overrides)
    return value


# --- subscription creation, readback, verification and renewal ---------------

def test_created_subscription_uses_mailbox_events_created_and_immutable_header():
    value = document()
    prepared = datetime.fromisoformat(value['prepared_at'])
    expected_expiry = ((prepared + timedelta(hours=71)).astimezone(timezone.utc)
                       .strftime('%Y-%m-%dT%H:%M:%SZ'))
    service, wire = make([{'status': 'success', 'data': {'id': 'subscription-1'}}])
    result = asyncio.run(OutlookCalendarSourceAdapter(service=service)
                         .create(value, CREDS, 'receiver-state'))
    assert result == {'subscription_id': 'subscription-1'}
    assert len(wire.calls) == 1
    method, url, token, args, options = wire.calls[0]
    assert (method, url, token) == ('POST', BASE + '/subscriptions', 'synthetic-token')
    assert args[0] == {
        'changeType': 'created,deleted',
        'notificationUrl': DEFAULT_CALLBACK,
        'lifecycleNotificationUrl': DEFAULT_CALLBACK,
        'resource': '/users/' + quote(U, safe='') + '/events',
        'expirationDateTime': expected_expiry,
        'clientState': 'receiver-state',
    }
    assert options == {'prefer_immutable_id': True}


def test_subscription_without_lifecycle_events_sends_only_immutable_mode():
    service, wire = make([{'status': 'success', 'data': {'id': 'subscription-1'}}])
    value = document()
    value.pop('lifecycle_events')
    asyncio.run(OutlookCalendarSourceAdapter(service=service)
                .create(value, CREDS, 'receiver-state'))
    args, options = wire.calls[0][3], wire.calls[0][4]
    assert 'lifecycleNotificationUrl' not in args[0]
    assert options == {'prefer_immutable_id': True}


@pytest.mark.parametrize('response,error', [
    ({'status': 'error', 'code': 409, 'message': 'private'}, 'Provider refused source enrollment'),
    ({'status': 'error', 'code': 500, 'message': 'private'}, 'Provider enrollment outcome is unavailable'),
])
def test_subscription_refusal_is_typed_and_safe(response, error):
    service, _ = make([response])
    with pytest.raises(Exception) as caught:
        asyncio.run(OutlookCalendarSourceAdapter(service=service)
                    .create(document(), CREDS, 'receiver-state'))
    assert str(caught.value) == error
    assert 'private' not in str(caught.value)


def test_readback_and_read_are_exact_subscription_paths():
    value = document()
    expected = observed(value)
    service, wire = make([{'status': 'success', 'data': expected}])
    adapter = OutlookCalendarSourceAdapter(service=service)
    assert asyncio.run(adapter.read('subscription-1', CREDS)) == expected
    assert wire.calls[0][:3] == ('GET', BASE + '/subscriptions/subscription-1', 'synthetic-token')
    assert adapter.verify(value, {'subscription_id': 'subscription-1'}, expected) is True
    assert adapter.verify(value, {'subscription_id': 'subscription-1'},
                          dict(expected, resource='/users/other/events')) is False
    assert adapter.verify(value, {'subscription_id': 'subscription-1'},
                          dict(expected, changeType='created')) is False
    assert adapter.verify(value, {'subscription_id': 'subscription-1'},
                          dict(expected, expirationDateTime='2026-12-03T22:00:00Z')) is False
    assert adapter.verify(value, None, expected) is False
    assert adapter.verify(value, {'subscription_id': ''}, expected) is False
    assert adapter.verify(value, {'subscription_id': 'subscription-1'}, None) is False
    digest = hashlib.sha256(b'receiver-state').hexdigest()
    with_state = document(receiver_state_digest=digest)
    state_observed = observed(with_state)
    assert adapter.verify(with_state, {'subscription_id': 'subscription-1'},
                          dict(state_observed, clientState='receiver-state')) is True
    assert adapter.verify(with_state, {'subscription_id': 'subscription-1'},
                          dict(state_observed, clientState='other-state')) is False


def test_inspect_subscription_distinguishes_native_absence_only():
    for response, expected in [
        ({'status': 'success', 'data': {'id': 'subscription-1'}}, 'present'),
        ({'status': 'error', 'code': 404, 'message': 'gone'}, 'missing'),
        ({'status': 'error', 'code': 401, 'message': 'auth'}, 'unavailable'),
    ]:
        service, _ = make([response])
        assert asyncio.run(OutlookCalendarSourceAdapter(service=service)
                           .inspect_subscription('subscription-1', CREDS)) == expected


def test_read_without_a_token_does_not_contact_transport():
    service, wire = make([])
    adapter = OutlookCalendarSourceAdapter(service=service)
    assert asyncio.run(adapter.read('subscription-1', {})) is None
    assert asyncio.run(adapter.read('subscription-1', None)) is None
    assert asyncio.run(adapter.read('subscription-1', {'access_token': '  '})) is None
    assert wire.calls == []
    service, _ = make([None])
    assert asyncio.run(OutlookCalendarSourceAdapter(service=service)
                       .read('subscription-1', CREDS)) is None


def test_renewal_patches_only_the_frozen_lease_and_verifies_readback():
    value = document(provider_subscription_id='subscription-1')
    adapter = OutlookCalendarSourceAdapter(service=object())
    now = datetime.now(timezone.utc)
    plan = adapter.renewal_material(value, now=now)
    service, wire = make([{'status': 'success', 'data': {'id': 'subscription-1'}}])
    assert asyncio.run(OutlookCalendarSourceAdapter(service=service)
                       .renew(value, CREDS, plan)) == {'subscription_id': 'subscription-1'}
    assert wire.calls[0][0] == 'PATCH'
    assert wire.calls[0][1] == BASE + '/subscriptions/subscription-1'
    assert wire.calls[0][3][0] == {'expirationDateTime': plan['expires_at']}
    assert OutlookCalendarSourceAdapter(service=object()).verify_renewal(
        value, {'subscription_id': 'subscription-1'},
        observed(value, expiry=plan['expires_at']), plan) is True
    assert OutlookCalendarSourceAdapter(service=object()).verify_renewal(
        value, {'subscription_id': 'subscription-1'},
        observed(value, expiry=plan['expires_at']),
        dict(plan, resource='/users/other/events')) is False


def test_renewal_malformed_transport_result_is_typed():
    value = document(provider_subscription_id='subscription-1')
    adapter = OutlookCalendarSourceAdapter(service=object())
    plan = adapter.renewal_material(value, now=datetime.now(timezone.utc))
    service, _ = make([None])
    with pytest.raises(ValueError, match='Provider renewal outcome is unavailable'):
        asyncio.run(OutlookCalendarSourceAdapter(service=service)
                    .renew(value, CREDS, plan))


def test_renewal_rejects_plan_drift_and_out_of_window_expiry():
    value = document(provider_subscription_id='subscription-1')
    adapter = OutlookCalendarSourceAdapter(service=object())
    now = datetime.now(timezone.utc)
    plan = adapter.renewal_material(value, now=now)
    service, wire = make([])
    with pytest.raises(ValueError, match='Renewal material does not match'):
        asyncio.run(OutlookCalendarSourceAdapter(service=service)
                    .renew(value, CREDS, dict(plan, resource='/users/other/events')))
    far = dict(plan, expires_at=(now + timedelta(days=8)).strftime('%Y-%m-%dT%H:%M:%SZ'))
    with pytest.raises(ValueError, match='outside the native lease window'):
        asyncio.run(OutlookCalendarSourceAdapter(service=service)
                    .renew(value, CREDS, far))
    assert wire.calls == []


# --- binding, identity and fixed delta scope --------------------------------

def test_binding_resolution_uses_delegated_default_calendar_and_frozen_window():
    service, wire = make(ids())
    adapter = OutlookCalendarSourceAdapter(service=service, window=(START, END))
    assert asyncio.run(adapter.resolve_delta_binding(CREDS)) == B
    assert [call[1] for call in wire.calls] == [
        BASE + '/me?$select=id', BASE + '/me/calendar?$select=id']
    assert all(call[2:] == ('synthetic-token', (), {}) for call in wire.calls)


def test_binding_resolution_proves_the_frozen_non_default_calendar():
    service, wire = make(ids())
    adapter = OutlookCalendarSourceAdapter(service=service)
    assert asyncio.run(adapter.resolve_delta_binding(
        CREDS, window=(START, END), calendar_id=C)) == B
    assert [call[1] for call in wire.calls] == [
        BASE + '/me?$select=id',
        BASE + '/users/' + quote(U, safe='') + '/calendars/' + quote(C, safe='')
        + '?$select=id']
    service, wire = make([{'status': 'success', 'data': {'id': U}},
                          {'status': 'success', 'data': {'id': 'other-calendar'}}])
    with pytest.raises(ValueError, match='binding changed'):
        asyncio.run(OutlookCalendarSourceAdapter(service=service)
                    .resolve_delta_binding(CREDS, window=(START, END), calendar_id=C))


def test_constructor_frozen_calendar_and_window_are_used_by_identity_checks():
    service, wire = make(ids())
    adapter = OutlookCalendarSourceAdapter(
        service=service, window=(START, END), calendar_id=C)
    assert asyncio.run(adapter.resolve_delta_binding(CREDS)) == B
    assert [call[1] for call in wire.calls] == [
        BASE + '/me?$select=id',
        BASE + '/users/' + quote(U, safe='') + '/calendars/' + quote(C, safe='')
        + '?$select=id']


def test_binding_resolution_refuses_missing_window_before_transport():
    service, wire = make([])
    with pytest.raises(ValueError, match='window is unavailable'):
        asyncio.run(OutlookCalendarSourceAdapter(service=service)
                    .resolve_delta_binding(CREDS))
    assert wire.calls == []


def test_changed_provider_identity_is_refused_before_delta_transport():
    service, wire = make([{'status': 'success', 'data': {'id': 'other'}},
                          {'status': 'success', 'data': {'id': C}}])
    with pytest.raises(ValueError, match='binding changed'):
        page(service)
    assert len(wire.calls) == 2


def test_created_event_identity_excludes_calendar_range_and_generation():
    adapter = OutlookCalendarSourceAdapter(service=object())
    value = document()
    original = adapter.event_identity('event-1', document=value)
    for change in ('calendar', 'range', 'generation', 'subject'):
        changed = copy.deepcopy(value)
        if change == 'calendar':
            changed['provider_binding']['calendar_id'] = 'another-calendar'
        elif change == 'range':
            changed['provider_binding']['start'] = '2026-11-01T00:00:00Z'
            changed['provider_binding']['end'] = '2026-11-08T00:00:00Z'
        elif change == 'generation':
            changed['operation_id'] = 'another-source-generation'
        else:
            changed['subject'] = 'Updated'
        assert adapter.event_identity('event-1', document=changed) == original
    changed = copy.deepcopy(value)
    changed['provider_binding']['user_id'] = 'another-mailbox'
    assert adapter.event_identity('event-1', document=changed) != original


@pytest.mark.parametrize('bad', [
    {k: v for k, v in B.items() if k != 'end'},
    dict(B, extra='value'),
    dict(B, user_id=''),
    dict(B, calendar_id='calendar/../other'),
    dict(B, start='2026-12-08T00:00:00Z', end='2026-12-01T00:00:00Z'),
    dict(B, start='2026-12-01T00:00:00', end=END),
    dict(B, start='2026-12-01 00:00:00Z', end=END),
    dict(B, start='not-a-time', end=END),
])
def test_provider_binding_is_exact_and_timezone_aware(bad):
    with pytest.raises(ValueError):
        OutlookCalendarSourceAdapter.provider_binding(bad)


def test_calendar_requires_the_exact_immutable_declaration():
    assert OutlookCalendarSourceAdapter.registration_options == {'event_id_type': 'immutable'}
    assert (OutlookCalendarSourceAdapter.registration_options
            != OutlookMailSourceAdapter.registration_options)
    for options in (None, {}, True, {'event_id_type': 'mutable'},
                    {'event_id_type': 'immutable', 'extra': 1},
                    {'message_id_type': 'immutable'}):
        value = document()
        value['source_options'] = options
        adapter = OutlookCalendarSourceAdapter(service=object())
        with pytest.raises(ValueError):
            adapter.material(value)
        with pytest.raises(ValueError):
            adapter.event_identity('event-1', document=value)


def test_create_refuses_missing_immutable_declaration_before_transport():
    value = document()
    value.pop('source_options')
    service, wire = make([])
    with pytest.raises(ValueError):
        asyncio.run(OutlookCalendarSourceAdapter(service=service)
                    .create(value, CREDS, 'receiver-state'))
    assert wire.calls == []


def test_missing_options_have_no_legacy_calendar_path():
    value = document()
    value.pop('source_options')
    adapter = OutlookCalendarSourceAdapter(service=object())
    with pytest.raises(ValueError):
        adapter.material(value)
    with pytest.raises(ValueError):
        adapter.event_identity('event-1', document=value)


# --- calendarView/delta coverage -------------------------------------------

def test_initial_delta_url_preserves_calendar_and_fixed_range():
    service, wire = make(ids() + [{'status': 'success', 'data': {
        'value': [], '@odata.deltaLink': D}}])
    assert page(service) == {'items': [], 'cursor': D, 'complete': True}
    assert wire.calls[2][1] == T
    assert ('startDateTime=' + quote(START, safe='')) in wire.calls[2][1]
    assert ('endDateTime=' + quote(END, safe='')) in wire.calls[2][1]
    assert wire.calls[2][2] == 'synthetic-token'
    assert wire.calls[2][4] == {'prefer_immutable_id': True}
    assert '$select' not in wire.calls[2][1]


def test_initial_delta_url_preserves_explicit_offset_window_verbatim():
    binding = dict(B, start='2026-12-01T00:00:00-08:00',
                   end='2026-12-08T00:00:00-08:00')
    service, wire = make(ids() + [{'status': 'success', 'data': {
        'value': [], '@odata.deltaLink': D}}])
    result = asyncio.run(OutlookCalendarSourceAdapter(service=service)
                         .read_delta_page(binding, CREDS))
    assert result['complete'] is True
    assert wire.calls[2][1] == _initial_url(binding)
    assert ('startDateTime=' + quote(binding['start'], safe='')) in wire.calls[2][1]
    assert ('endDateTime=' + quote(binding['end'], safe='')) in wire.calls[2][1]


def test_next_page_is_forwarded_unchanged_and_a_loop_is_refused():
    service, wire = make(ids() + [{'status': 'success', 'data': {
        'value': [], '@odata.nextLink': N}}])
    assert page(service) == {'items': [], 'cursor': N, 'complete': False}
    service, wire = make(ids() + [{'status': 'success', 'data': {
        'value': [], '@odata.nextLink': N}}])
    with pytest.raises(ValueError, match='cursor loop'):
        page(service, N)
    assert wire.calls[2][1] == N


def test_delta_rows_are_coverage_only_and_updated_rows_never_become_creations():
    rows = [
        event_row(),
        event_row(id='occurrence-1', type='occurrence', seriesMasterId='series-1',
                  createdDateTime='2026-11-20T09:00:00Z',
                  lastModifiedDateTime='2026-12-02T09:00:00Z'),
        event_row(id='exception-1', type='exception', seriesMasterId='series-1',
                  originalStart='2026-12-03T10:00:00Z'),
        {'id': 'deleted-event', '@removed': {'reason': 'deleted'}},
    ]
    service, _ = make(ids() + [{'status': 'success', 'data': {
        'value': rows, '@odata.deltaLink': D}}])
    result = page(service, include_evidence=True)
    assert result == {'items': [], 'removed': ['deleted-event'],
                      'cursor': D, 'complete': True}
    # Even a cancelled-looking non-tombstone row is never a creation.
    assert all(item['id'] != 'exception-1' for item in result['items'])


def test_tombstones_without_evidence_are_skipped_but_still_validated():
    service, _ = make(ids() + [{'status': 'success', 'data': {
        'value': [{'id': 'deleted-event', '@removed': {'reason': 'deleted'}}],
        '@odata.deltaLink': D}}])
    assert page(service) == {'items': [], 'cursor': D, 'complete': True}
    service, _ = make(ids() + [{'status': 'success', 'data': {
        'value': [{'@removed': {'reason': 'deleted'}}], '@odata.deltaLink': D}}])
    with pytest.raises(ValueError):
        page(service, include_evidence=True)


def test_delta_notification_refuses_to_invent_a_creation():
    adapter = OutlookCalendarSourceAdapter(service=object())
    with pytest.raises(ValueError, match='coverage-only'):
        adapter.delta_notification({'id': 'event-1'}, document())
    with pytest.raises(ValueError, match='coverage-only'):
        adapter.delta_notification({'id': 'deleted-event'}, document())


# --- created notification and content readback ------------------------------

def test_created_notification_reference_and_content_readback():
    value = document()
    service, wire = make([{'status': 'success', 'data': event_row(
        type='occurrence', seriesMasterId='series-1')}])
    adapter = OutlookCalendarSourceAdapter(service=service)
    notification = created()
    reference = adapter.event_reference(notification, value)
    assert reference == {
        'event_type': 'calendar.event.created',
        'provider_event_id': adapter.event_identity('event-1', document=value),
    }
    event = asyncio.run(adapter.message_event(notification, CREDS, document=value))
    assert event['event_type'] == 'calendar.event.created'
    assert event['provider_event_id'] == reference['provider_event_id']
    assert event['payload']['event_id'] == 'event-1'
    assert event['payload']['seriesMasterId'] == 'series-1'
    assert event['payload']['type'] == 'occurrence'
    assert adapter.event_occurred_at(event) == datetime(
        2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    assert wire.calls[0][:3] == (
        'GET', BASE + '/users/' + quote(U, safe='') + '/events/event-1',
        'synthetic-token')
    assert wire.calls[0][4] == {'prefer_immutable_id': True}


def test_recurring_instance_identity_uses_the_instance_id_not_the_series():
    value = document()
    service, wire = make([{'status': 'success', 'data': event_row(
        id='occurrence-1', type='occurrence', seriesMasterId='series-1')}])
    adapter = OutlookCalendarSourceAdapter(service=service)
    event = asyncio.run(adapter.message_event(created('occurrence-1'), CREDS,
                                              document=value))
    assert event['provider_event_id'] == adapter.event_identity(
        'occurrence-1', document=value)
    assert event['provider_event_id'] != adapter.event_identity(
        'series-1', document=value)
    assert wire.calls[0][1].endswith('/events/occurrence-1')


def test_null_optional_event_fields_are_accepted():
    service, _ = make([{'status': 'success', 'data': event_row(
        type=None, seriesMasterId=None, isCancelled=None, isAllDay=None)}])
    event = asyncio.run(OutlookCalendarSourceAdapter(service=service)
                        .message_event(created(), CREDS, document=document()))
    assert event['payload']['id'] == 'event-1'
    assert event['provider_event_id'] == OutlookCalendarSourceAdapter(
        service=object()).event_identity('event-1', document=document())


@pytest.mark.parametrize('notification', [
    {'changeType': 'updated', 'resourceData': {'id': 'event-1'}},
    {'changeType': 'deleted', 'resourceData': {'id': 'event-1'}},
    {'changeType': 'Created', 'resourceData': {'id': 'event-1'}},
    {'changeType': None, 'resourceData': {'id': 'event-1'}},
    {'resourceData': {'id': 'event-1'}},
    {'changeType': 'created'},
    {'changeType': 'created', 'resourceData': {}},
    {'changeType': 'created', 'resourceData': {'id': ''}},
    {'changeType': 'created', 'resourceData': {'id': 'event-1',
                                               '@removed': {'reason': 'deleted'}}},
    {'changeType': 'created', 'resourceData': {'id': 'event-1',
                                               '@odata.type': '#microsoft.graph.message'}},
])
def test_updated_removed_and_malformed_notifications_are_refused_before_transport(notification):
    service, wire = make([])
    adapter = OutlookCalendarSourceAdapter(service=service)
    with pytest.raises(ValueError):
        adapter.event_reference(notification, document())
    with pytest.raises(ValueError):
        asyncio.run(adapter.message_event(notification, CREDS, document=document()))
    assert wire.calls == []


def test_content_readback_refuses_mismatched_cancelled_and_removed_events():
    for row in (
            event_row(id='different-event'),
            event_row(isCancelled=True),
            event_row(isCancelled='true'),
            dict(event_row(), **{'@removed': {'reason': 'deleted'}}),
            event_row(createdDateTime='not-a-time'),
            event_row(start={'dateTime': '2026-12-02T10:00:00Z'}),
            event_row(type='unexpected'),
    ):
        service, wire = make([{'status': 'success', 'data': row}])
        with pytest.raises(ValueError):
            asyncio.run(OutlookCalendarSourceAdapter(service=service)
                        .message_event(created(), CREDS, document=document()))


@pytest.mark.parametrize('bad', [
    None, {}, {'payload': None}, {'payload': {}}, {'payload': []},
    {'payload': {'createdDateTime': 'not-a-time'}},
    {'payload': {'createdDateTime': '2026-12-01T09:00:00'}},
    {'payload': {'createdDateTime': 1}},
])
def test_event_occurred_at_requires_a_timezone_aware_created_time(bad):
    with pytest.raises(ValueError):
        OutlookCalendarSourceAdapter.event_occurred_at(bad)


def test_message_event_refuses_malformed_options_before_any_transport():
    for options in (None, {}, {'event_id_type': 'mutable'}):
        value = document()
        value['source_options'] = options
        service, wire = make([])
        with pytest.raises(ValueError):
            asyncio.run(OutlookCalendarSourceAdapter(service=service)
                        .message_event(created(), CREDS, document=value))
        assert wire.calls == []


# --- cursor, page and error hygiene ----------------------------------------

@pytest.mark.parametrize('cursor', [
    N.replace(quote(U, safe=''), 'other-user'),
    N.replace(quote(C, safe=''), 'other-calendar'),
    N.replace('/v1.0/', '/beta/'),
    N.replace('graph.microsoft.com', 'graph.microsoft.com.evil'),
    N.replace('https://', 'http://'),
    N.replace('graph.microsoft.com', 'graph.microsoft.com:444'),
    N.replace('https://', 'https://u:p@'),
    N + '#fragment',
    N.replace('/calendarView/delta', '/calendarView/delta/extra'),
    BASE + '/users/' + quote(U, safe='') + '/calendars/'
    + quote(C, safe='') + '/calendarView/delta',
    BASE + '/users/' + quote(U, safe='') + '/calendars/'
    + quote(C, safe='') + '/calendarView/delta?$skiptoken=',
    BASE + '/users/' + quote(U, safe='') + '/calendars/'
    + quote(C, safe='') + '/calendarView/delta?$skiptoken=a&$deltatoken=b',
    BASE + '/users/' + quote(U, safe='') + '/calendars/'
    + quote(C, safe='') + '/calendarView/delta?$top=2',
    BASE + '/users/' + quote(U, safe='') + '/calendars/'
    + quote(C, safe='') + '/calendarView/delta?startDateTime=' + quote(START),
    BASE + '/users/' + quote(U, safe='') + '/calendars/'
    + quote(C, safe='') + '/calendarView/delta?$skiptoken=a%20b',
])
def test_cursor_rejects_scope_drift_before_delta_transport(cursor):
    service, wire = make(ids())
    with pytest.raises(ValueError):
        page(service, cursor)
    assert len(wire.calls) == 2


def test_odata_style_cursor_is_supported_for_the_same_binding():
    odata = (BASE + "/users('" + quote(U, safe='') + "')/calendars('"
             + quote(C, safe='') + "')/calendarView/delta?$deltatoken=opaque")
    service, wire = make(ids() + [{'status': 'success', 'data': {
        'value': [], '@odata.deltaLink': odata}}])
    assert page(service, odata)['complete'] is True
    assert wire.calls[2][1] == odata


@pytest.mark.parametrize('response', [
    {'status': 'error', 'code': 410, 'message': 'secret'},
    {'status': 'error', 'code': 400,
     'message': '{"error":{"code":"syncStateNotFound"}}'},
])
def test_provider_reset_is_typed_and_safe(response):
    service, _ = make(ids() + [response])
    with pytest.raises(DeltaResetRequired, match='Calendar delta cursor must be reset'):
        page(service, N)


def test_delta_failure_and_transport_exception_do_not_leak_secrets(caplog):
    service, _ = make(ids() + [{'status': 'error', 'code': 500,
                                'message': 'private-token opaque-cursor'}])
    with pytest.raises(ValueError, match='Calendar delta page is unavailable') as caught:
        page(service, N)
    assert 'private-token' not in str(caught.value)
    assert 'opaque-cursor' not in caplog.text

    service, _ = make(ids())
    async def broken(*args, **kwargs):
        raise RuntimeError('private-token opaque-cursor')
    service._make_graph_request = broken
    with pytest.raises(ValueError, match='Calendar transport is unavailable') as caught:
        page(service)
    assert 'private-token' not in str(caught.value)


def test_cancellation_propagates_from_delta_and_identity_transport():
    async def cancelled(*args, **kwargs):
        raise asyncio.CancelledError()
    service, _ = make([])
    service._make_graph_request = cancelled
    with pytest.raises(asyncio.CancelledError):
        page(service)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(OutlookCalendarSourceAdapter(service=service, window=(START, END))
                    .resolve_delta_binding(CREDS))


@pytest.mark.parametrize('data', [
    {},
    {'value': []},
    {'value': [], '@odata.nextLink': 1},
    {'value': [], '@odata.nextLink': ''},
    {'value': [], '@odata.nextLink': N, '@odata.deltaLink': D},
    {'value': 'x', '@odata.deltaLink': D},
    {'value': [{}] * 101, '@odata.deltaLink': D},
    {'value': [{}], '@odata.deltaLink': D},
    {'value': [{'id': 'event-1'}], '@odata.deltaLink': D},
    {'value': [{'id': 'event-1', 'createdDateTime': 'bad'}], '@odata.deltaLink': D},
    {'value': [{'id': 'event-1', 'createdDateTime': '2026-12-01T00:00:00'}],
     '@odata.deltaLink': D},
    {'value': [{'id': 1, 'createdDateTime': '2026-12-01T00:00:00Z'}],
     '@odata.deltaLink': D},
    {'value': [{'@removed': {'reason': 'deleted'}}], '@odata.deltaLink': D},
    {'value': ['not-an-object'], '@odata.deltaLink': D},
])
def test_malformed_delta_pages_are_refused(data):
    service, _ = make(ids() + [{'status': 'success', 'data': data}])
    with pytest.raises(ValueError):
        page(service, include_evidence=True)


def test_shared_pending_page_bound_accepts_one_hundred_rows():
    rows = [event_row(id='event-' + str(index)) for index in range(100)]
    service, _ = make(ids() + [{'status': 'success', 'data': {
        'value': rows, '@odata.deltaLink': D}}])
    result = page(service, include_evidence=True)
    assert result == {'items': [], 'removed': [], 'cursor': D, 'complete': True}


def test_empty_intermediate_next_page_continues():
    service, wire = make(ids() + [
        {'status': 'success', 'data': {'value': [], '@odata.nextLink': N}},
    ] + ids() + [
        {'status': 'success', 'data': {'value': [], '@odata.deltaLink': D}},
    ])
    adapter = OutlookCalendarSourceAdapter(service=service)
    first = asyncio.run(adapter.read_delta_page(B, CREDS))
    assert first == {'items': [], 'cursor': N, 'complete': False}
    second = asyncio.run(adapter.read_delta_page(B, CREDS, first['cursor']))
    assert second == {'items': [], 'cursor': D, 'complete': True}
    assert wire.calls[2][1] == T and wire.calls[5][1] == N


# --- registration boundary ---------------------------------------------------

def test_calendar_domain_selects_the_same_native_connection_without_new_integration_id():
    adapter = source_adapter('outlook', domain='calendar')
    assert isinstance(adapter, OutlookCalendarSourceAdapter)
    assert adapter.source == 'outlook'
    assert source_adapter('microsoft365', domain='calendar').source == 'microsoft365'
    # The historical default mail source key still maps to the mail adapter.
    assert isinstance(source_adapter('outlook'), OutlookMailSourceAdapter)
    assert 'outlook_calendar' not in source_event_catalog()
    assert set(OutlookCalendarSourceAdapter.event_types) == {'calendar.event.created'}
    assert OutlookCalendarSourceAdapter.oauth_provider == 'microsoft'
    assert OutlookCalendarSourceAdapter.binds_provider_identity is True
    assert OutlookCalendarSourceAdapter.event_observation_version == 1
    assert OutlookCalendarSourceAdapter.event_reservation_version == 1
    assert OutlookCalendarSourceAdapter.delta_proves_creation is False
    assert set(OutlookCalendarSourceAdapter.lifecycle_events) == {
        'reauthorizationRequired', 'missed', 'subscriptionRemoved'}


def test_invalid_source_name_is_refused_without_touching_graph():
    with pytest.raises(ValueError, match='Unsupported native calendar source'):
        OutlookCalendarSourceAdapter(source='outlook_calendar', service=object())
