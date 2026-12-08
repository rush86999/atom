"""Native Outlook calendar *creation* events on an existing Outlook connection.

This adapter is selected by the ``calendar`` source event domain; it does not
introduce a second integration id.  One ``outlook``/``microsoft365`` connection
therefore owns an independent mail registration and calendar registration.

Provider contract
-----------------
* Change-notification subscriptions are created on ``users/{id}/events`` with
  ``Prefer: IdType="ImmutableId"``.  Creation admission requires the
  notification ``changeType`` to be exactly ``created``; ``updated``,
  ``deleted``, lifecycle and resource-less notifications are refused.
* Content readback is one ``GET users/{id}/events/{event-id}`` with the same
  immutable-id preference.  The returned id must match exactly (Graph ids are
  case-sensitive) and a cancelled/removed event is refused.
* Immutable event ids survive moves within the mailbox; Graph changes them when
  an item moves to an archive mailbox or is exported and re-imported.  Identity
  is namespaced by mailbox principal and the exact id; no synthetic migration
  is attempted.
* ``calendarView/delta`` runs against one calendar and one explicit, fixed
  ``startDateTime``/``endDateTime`` window.  Graph binds that window into the
  opaque ``@odata.nextLink``/``@odata.deltaLink`` state tokens; the adapter
  forwards those links unchanged and validates the user/calendar path.  Range
  drift inside an opaque token cannot be decoded locally, so bindings preserve
  the exact window strings and the initial URL always rebuilds them.
* ``calendarView/delta`` is coverage only.  A non-tombstone row in an
  incremental delta is a full event object and does not say whether it was
  created or later updated.  Therefore this adapter never turns a delta row
  into ``calendar.event.created``.  ``removed`` evidence records tombstones
  when requested and nothing else.
* Recurring series are expanded by calendarView into the single instances,
  occurrences and exceptions that intersect the fixed window.  Each row has
  its own event id; immutable instance ids are preserved exactly and are never
  rewritten to a ``seriesMasterId``.  A series/occurrence deletion arrives as a
  tombstone and is never a creation.  A creation notification is accepted only
  for the exact immutable id it carries; this adapter never expands a series
  master into occurrences itself, and delta-expanded instances remain
  coverage-only.
* The shared subscription transport automatically appends ``,deleted`` to a
  ``created`` plan.  The plan records the effective ``created,deleted`` value
  for readback verification; creation classification remains notification
  ``changeType == "created"``.

Integration / replay limits
---------------------------
* Durable registration freezes a four-key provider binding (user, calendar,
  start, end) and this adapter reconstructs that exact scope for later
  credential identity checks.  ``delta_proves_creation`` is False, so shared
  lease maintenance never rents the mail catch-up path or clears a ``missed``
  lifecycle challenge with calendar-view coverage.
* Replaying missed creations is not implemented.  The stable v1.0
  ``calendarView/delta`` endpoint cannot distinguish a creation from an update,
  and the non-calendar-view event delta that could express creation intent is
  beta-only.  Only subscription notifications plus content readback prove a
  creation here; a future first-seen ledger or a supported created-only delta
  is required for replay.
* Native notifications are mailbox-wide (``users/{id}/events``) while delta
  coverage is intentionally one calendar and one fixed window.  A creation
  outside the delta scope can still be admitted from its notification, but it
  cannot be replayed from delta.
* Tombstone ids are surfaced only in the per-page ``removed`` evidence when
  requested; no durable deletion ledger, delete-event admission or cross-page
  tombstone replay is implemented.
* Provider reads are synthetic-contract tested only.  No live Graph endpoint is
  contacted and no credentials are read by this module.

References (v1.0): Microsoft Graph delta query for events in a calendar view and
immutable identifiers for Outlook resources.
"""
from datetime import datetime, timedelta, timezone
import hashlib
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from core.workflow_event_source_adapters import (
    DeltaResetRequired,
    _id,
    _path_id,
    _reset_required,
)
from core.workflow_event_source_enrollment import EnrollmentRefused


_BASE = 'https://graph.microsoft.com/v1.0'
_EVENT_TYPE = 'calendar.event.created'
_BINDING_KEYS = frozenset(('user_id', 'calendar_id', 'start', 'end'))
_OPTIONS = {'event_id_type': 'immutable'}
_LEASE = timedelta(hours=71)
# The shared catch-up page stores at most 100 items + tombstones.  Keep the
# provider page within that durable bound; the adapter does not set an
# unsupported delta $select/$top option to change it.
_MAX_PAGE = 100
_EVENT_TYPES = ('singleInstance', 'occurrence', 'exception', 'seriesMaster')


def _instant(value):
    """Validate one timezone-aware ISO 8601 instant and return it unchanged."""
    if (not isinstance(value, str) or not value or value.strip() != value
            or any(c.isspace() for c in value)
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError('Calendar delta window is invalid')
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (TypeError, ValueError):
        raise ValueError('Calendar delta window is invalid') from None
    if stamp.tzinfo is None:
        raise ValueError('Calendar delta window is invalid')
    return value, stamp


def _window(value):
    """Require an ordered, explicit, timezone-aware fixed window."""
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError('Calendar delta window is invalid')
    start, start_at = _instant(value[0])
    end, end_at = _instant(value[1])
    if not start_at < end_at:
        raise ValueError('Calendar delta window is invalid')
    return start, end


def _calendar_cursor(cursor, binding):
    """Validate a user+calendar calendarView/delta continuation exactly.

    Only opaque state tokens are accepted.  Paging/range parameters must stay
    inside Graph's tokens; forwarding caller-supplied alternatives would let a
    cursor drift to another calendar or range.
    """
    if (not isinstance(cursor, str) or not cursor
            or any(c.isspace() for c in cursor)):
        raise ValueError('Calendar delta cursor is invalid')
    try:
        parts = urlsplit(cursor)
        port = parts.port
    except ValueError:
        raise ValueError('Calendar delta cursor is invalid') from None
    if (parts.scheme.lower() != 'https' or parts.hostname != 'graph.microsoft.com'
            or parts.username is not None or parts.password is not None
            or parts.fragment or (port is not None and port != 443)):
        raise ValueError('Calendar delta cursor is invalid')
    path = parts.path.split('/')
    if (len(path) < 3 or path[0] or path[1] != 'v1.0'
            or any(p in ('.', '..') for p in
                   unquote(parts.path).replace('\\', '/').split('/'))):
        raise ValueError('Calendar delta cursor is invalid')
    remaining = path[2:]
    if (_path_id(remaining, 'users') != binding['user_id']
            or _path_id(remaining, 'calendars') != binding['calendar_id']):
        raise ValueError('Calendar delta cursor is invalid')
    if (len(remaining) != 2 or remaining[0].casefold() != 'calendarview'
            or remaining[1].casefold() != 'delta'):
        raise ValueError('Calendar delta cursor is invalid')
    query = parse_qsl(parts.query, keep_blank_values=True)
    names = [name for name, _ in query]
    if (len(names) != 1 or names[0] not in ('$skiptoken', '$deltatoken')
            or any(not value or any(c.isspace() or ord(c) < 32 or ord(c) == 127
                                    for c in value)
                   for _, value in query)):
        raise ValueError('Calendar delta cursor is invalid')
    return cursor


def _initial_url(binding):
    return (_BASE + '/users/' + quote(binding['user_id'], safe='')
            + '/calendars/' + quote(binding['calendar_id'], safe='')
            + '/calendarView/delta?startDateTime=' + quote(binding['start'], safe='')
            + '&endDateTime=' + quote(binding['end'], safe=''))


def _period(value):
    if (not isinstance(value, dict)
            or not isinstance(value.get('dateTime'), str) or not value['dateTime']
            or not isinstance(value.get('timeZone'), str) or not value['timeZone']):
        raise ValueError('Calendar event content is malformed')


def _created_notification_id(notification):
    """Creation is only provable by an explicit Graph ``created`` notification."""
    if not isinstance(notification, dict) or notification.get('changeType') != 'created':
        raise ValueError('Notification is not a new calendar event')
    resource = notification.get('resourceData')
    if not isinstance(resource, dict):
        raise ValueError('Notification calendar event identity is unavailable')
    if '@removed' in resource:
        raise ValueError('Notification is not a new calendar event')
    kind = resource.get('@odata.type')
    if (kind is not None and (not isinstance(kind, str)
                              or kind.casefold() != '#microsoft.graph.event')):
        raise ValueError('Notification calendar event identity is unavailable')
    return _id(resource.get('id'))


class OutlookCalendarSourceAdapter:
    event_types = (_EVENT_TYPE,)
    oauth_provider = 'microsoft'
    binds_provider_identity = True
    registration_options = dict(_OPTIONS)
    event_observation_version = 1
    event_reservation_version = 1
    lifecycle_events = ('reauthorizationRequired', 'missed', 'subscriptionRemoved')
    # calendarView/delta proves observation of the fixed view only. It never
    # proves a creation, so it must not satisfy a missed-creation challenge.
    delta_proves_creation = False

    def __init__(self, source='outlook', service=None, *, window=None,
                 calendar_id=None):
        if source not in ('outlook', 'microsoft365'):
            raise ValueError('Unsupported native calendar source')
        self.source = source
        if service is None:
            from integrations.microsoft365_service import Microsoft365Service
            service = Microsoft365Service(config={})
        self.service = service
        self.window = _window(window) if window is not None else None
        self.calendar_id = _id(calendar_id) if calendar_id is not None else None

    @staticmethod
    def _token(credentials):
        token = credentials.get('access_token') if isinstance(credentials, dict) else None
        if (not isinstance(token, str) or not token.strip()
                or any(ord(c) < 32 or ord(c) == 127 for c in token)):
            raise ValueError('Calendar credentials are unavailable')
        return token

    async def _request(self, token, url, *, immutable_ids=False):
        # Provider/cursor text may contain credentials.  Keep it out of errors;
        # cancellation is a BaseException and still propagates.
        try:
            return await self.service._make_graph_request(
                'GET', url, token,
                **({'prefer_immutable_id': True} if immutable_ids else {}))
        except Exception:
            raise ValueError('Calendar transport is unavailable') from None

    async def _resolve_id(self, token, path):
        response = await self._request(token, _BASE + path)
        data = (response.get('data')
                if isinstance(response, dict) and response.get('status') == 'success'
                else None)
        if not isinstance(data, dict):
            raise ValueError('Calendar binding is unavailable')
        return _id(data.get('id'))

    async def resolve_delta_binding(self, credentials, *, window=None, calendar_id=None):
        """Resolve the delegated user and the frozen calendar/window scope.

        Without ``calendar_id`` the default calendar is resolved (the only
        sensible initial enrollment target).  A durable source passes its
        frozen calendar id so readback proves the exact same calendar instead
        of silently accepting a changed default.
        """
        token = self._token(credentials)
        if window is None:
            if self.window is None:
                raise ValueError('Calendar delta window is unavailable')
            window = self.window
        if calendar_id is None:
            calendar_id = self.calendar_id
        start, end = _window(window)
        user_id = await self._resolve_id(token, '/me?$select=id')
        if calendar_id is None:
            resolved_calendar = await self._resolve_id(token, '/me/calendar?$select=id')
        else:
            calendar_id = _id(calendar_id)
            resolved_calendar = await self._resolve_id(
                token, '/users/' + quote(user_id, safe='') + '/calendars/'
                + quote(calendar_id, safe='') + '?$select=id')
            if resolved_calendar != calendar_id:
                raise ValueError('Calendar delta binding changed')
        return {'user_id': user_id, 'calendar_id': resolved_calendar,
                'start': start, 'end': end}

    async def resolve_document_binding(self, credentials, document):
        """Reconstruct frozen calendar scope for a later credential check.

        Enrollment freezes one server-selected window. Retries and callbacks
        must compare against exactly that durable scope rather than computing a
        new current window, which would look like a changed provider identity.
        """
        binding = self.provider_binding(document.get('provider_binding'))
        return await self.resolve_delta_binding(
            credentials, window=(binding['start'], binding['end']),
            calendar_id=binding['calendar_id'])

    def validate_delta_cursor(self, binding, cursor):
        return _calendar_cursor(cursor, self.provider_binding(binding))

    @staticmethod
    def provider_binding(value):
        if not isinstance(value, dict) or set(value) != _BINDING_KEYS:
            raise ValueError('Native provider binding is invalid')
        start, end = _window((value.get('start'), value.get('end')))
        return {'user_id': _id(value.get('user_id')),
                'calendar_id': _id(value.get('calendar_id')),
                'start': start, 'end': end}

    @staticmethod
    def _immutable_ids(document):
        if document is None or 'source_options' not in document:
            return False
        if document['source_options'] != _OPTIONS:
            raise ValueError('Native source identity mode is invalid')
        OutlookCalendarSourceAdapter.provider_binding(document.get('provider_binding'))
        return True

    def event_identity(self, event_id, *, document=None):
        event_id = _id(event_id)
        if not self._immutable_ids(document):
            raise ValueError('Canonical calendar event identity is unavailable')
        # Namespace by mailbox principal, not calendar, range, source
        # generation or mutable content.  Immutable ids survive a move within
        # the mailbox, and the native subscription is mailbox-wide.
        principal = self.provider_binding(document['provider_binding'])['user_id']
        return (_EVENT_TYPE + ':' + hashlib.sha256(principal.encode()).hexdigest()
                + ':' + event_id)

    def material(self, document):
        if not isinstance(document, dict):
            raise ValueError('Calendar enrollment material is invalid')
        if not self._immutable_ids(document):
            raise ValueError('Canonical calendar event identity is unavailable')
        binding = self.provider_binding(document['provider_binding'])
        prepared = datetime.fromisoformat(document['prepared_at'])
        if prepared.tzinfo is None:
            raise ValueError('Source preparation time has no timezone')
        material = {
            # The shared transport appends ',deleted' to a created plan.  Record
            # the effective value so the provider readback verifies what was
            # actually sent.  Admission still requires changeType == 'created'.
            'resource': '/users/' + quote(binding['user_id'], safe='') + '/events',
            'change_type': 'created,deleted',
            'callback_url': document['callback_url'],
            'expires_at': (prepared + _LEASE).astimezone(timezone.utc).strftime(
                '%Y-%m-%dT%H:%M:%SZ'),
            'event_id_type': 'immutable',
        }
        if document.get('lifecycle_events'):
            material['lifecycle_callback_url'] = document['callback_url']
        return material

    async def create(self, document, credentials, client_state):
        plan = self.material(document)
        lifecycle_kwargs = {}
        if 'lifecycle_callback_url' in plan:
            lifecycle_kwargs['lifecycle_notification_url'] = plan['lifecycle_callback_url']
        if plan.get('event_id_type') == 'immutable':
            lifecycle_kwargs['immutable_ids'] = True
        response = await self.service.create_subscription(
            self._token(credentials), plan['resource'], plan['change_type'],
            plan['callback_url'], plan['expires_at'],
            client_state=client_state, **lifecycle_kwargs)
        if not isinstance(response, dict) or response.get('status') != 'success':
            code = response.get('code') if isinstance(response, dict) else None
            if type(code) is int and code in (400, 401, 403, 404, 409, 422):
                raise EnrollmentRefused('Provider refused source enrollment')
            raise ValueError('Provider enrollment outcome is unavailable')
        data = response.get('data')
        return {'subscription_id': data.get('id') if isinstance(data, dict) else None}

    async def inspect_subscription(self, subscription_id, credentials):
        """Only a native 404 proves absence; authentication/outages are unknown."""
        response = await self.service._make_graph_request(
            'GET', self.service.base_url + '/subscriptions/'
            + quote(subscription_id, safe=''), self._token(credentials))
        if isinstance(response, dict) and response.get('status') == 'success':
            return 'present'
        if isinstance(response, dict) and type(response.get('code')) is int and response['code'] == 404:
            return 'missing'
        return 'unavailable'

    async def read(self, subscription_id, credentials):
        token = credentials.get('access_token') if isinstance(credentials, dict) else None
        if (not isinstance(token, str) or not token.strip()
                or any(ord(c) < 32 or ord(c) == 127 for c in token)):
            return None
        response = await self.service._make_graph_request(
            'GET', self.service.base_url + '/subscriptions/'
            + quote(subscription_id, safe=''), token)
        return (response.get('data') if isinstance(response, dict)
                and response.get('status') == 'success' else None)

    def renewal_material(self, document, *, now):
        """Freeze a new lease separately; never mutate the enrollment plan."""
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise ValueError('Renewal time has no timezone')
        plan = self.material(document)
        return dict(plan, expires_at=(now + _LEASE).astimezone(
            timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))

    def _renewal_plan(self, document, plan):
        original = self.material(document)
        if (not isinstance(plan, dict) or set(plan) != set(original)
                or any(plan.get(key) != original[key]
                       for key in original if key != 'expires_at')):
            raise ValueError('Renewal material does not match enrollment')
        try:
            expiry = datetime.fromisoformat(plan['expires_at'].replace('Z', '+00:00'))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Renewal expiry is invalid') from None
        if expiry.tzinfo is None:
            raise ValueError('Renewal expiry has no timezone')
        return plan

    async def renew(self, document, credentials, plan):
        """One native PATCH only; the durable caller owns claims and recovery."""
        plan = self._renewal_plan(document, plan)
        subscription_id = document.get('provider_subscription_id')
        token = self._token(credentials)
        if (not isinstance(subscription_id, str) or not subscription_id.strip()):
            raise ValueError('Renewal target or credential is unavailable')
        expiry = datetime.fromisoformat(plan['expires_at'].replace('Z', '+00:00'))
        now = datetime.now(timezone.utc)
        if not now < expiry <= now + _LEASE:
            raise ValueError('Renewal expiry is outside the native lease window')
        response = await self.service._make_graph_request(
            'PATCH', self.service.base_url + '/subscriptions/'
            + quote(subscription_id, safe=''), token,
            {'expirationDateTime': plan['expires_at']})
        if not isinstance(response, dict) or response.get('status') != 'success':
            code = response.get('code') if isinstance(response, dict) else None
            if type(code) is int and code in (400, 401, 403, 404, 409, 422):
                raise EnrollmentRefused('Provider refused source renewal')
            raise ValueError('Provider renewal outcome is unavailable')
        # A success acknowledgement is not lease proof; the caller must GET.
        return {'subscription_id': subscription_id}

    def verify_renewal(self, document, receipt, observed, plan):
        try:
            plan = self._renewal_plan(document, plan)
        except ValueError:
            return False
        if (not isinstance(receipt, dict)
                or not isinstance(document.get('provider_subscription_id'), str)
                or not document['provider_subscription_id'].strip()
                or receipt.get('subscription_id') != document['provider_subscription_id']):
            return False
        return self._verify_plan(document, receipt, observed, plan)

    def verify(self, document, receipt, observed):
        return self._verify_plan(document, receipt, observed, self.material(document))

    def _verify_plan(self, document, receipt, observed, plan):
        if (not isinstance(receipt, dict)
                or not isinstance(receipt.get('subscription_id'), str)
                or not receipt['subscription_id']
                or not isinstance(observed, dict)
                or observed.get('id') != receipt['subscription_id']):
            return False
        if any(observed.get(k) != plan[v] for k, v in (
                ('resource', 'resource'), ('changeType', 'change_type'),
                ('notificationUrl', 'callback_url'))):
            return False
        if ('lifecycle_callback_url' in plan
                and observed.get('lifecycleNotificationUrl') != plan['lifecycle_callback_url']):
            return False
        try:
            expiry = datetime.fromisoformat(
                str(observed.get('expirationDateTime', '')).replace('Z', '+00:00'))
            expected_expiry = datetime.fromisoformat(plan['expires_at'].replace('Z', '+00:00'))
            if (expiry.tzinfo is None or expiry <= datetime.now(timezone.utc)
                    or expiry != expected_expiry):
                return False
        except ValueError:
            return False
        # Graph documents clientState as write-only/null on reads.  Do not
        # invent a returned value; the actual callback must prove delivery.
        returned_state = observed.get('clientState')
        if returned_state is not None:
            expected_state = document.get('receiver_state_digest')
            if (not isinstance(returned_state, str)
                    or not isinstance(expected_state, str)
                    or hashlib.sha256(returned_state.encode()).hexdigest()
                    != expected_state):
                return False
        return True

    async def read_delta_page(self, binding, credentials, cursor=None, *, include_evidence=False):
        """Advance one calendar-scoped, fixed-window coverage page.

        Non-tombstone rows are validated but deliberately not returned as
        ``items``: the stable calendarView delta stream does not prove whether
        such a row is a creation or an update.  ``removed`` is evidence only and
        never becomes a creation.
        """
        binding = self.provider_binding(binding)
        token = self._token(credentials)
        fresh = await self.resolve_delta_binding(
            credentials, window=(binding['start'], binding['end']),
            calendar_id=binding['calendar_id'])
        if fresh != binding:
            raise ValueError('Calendar delta binding changed')
        url = _initial_url(binding) if cursor is None else _calendar_cursor(cursor, binding)
        response = await self._request(token, url, immutable_ids=True)
        if not isinstance(response, dict) or response.get('status') != 'success':
            if isinstance(response, dict) and (
                    (type(response.get('code')) is int and response['code'] == 410)
                    or _reset_required(response)):
                raise DeltaResetRequired('Calendar delta cursor must be reset') from None
            raise ValueError('Calendar delta page is unavailable') from None
        page = response.get('data')
        values = page.get('value') if isinstance(page, dict) else None
        if not isinstance(values, list) or len(values) > _MAX_PAGE:
            raise ValueError('Calendar delta page is malformed') from None
        nxt, delta = page.get('@odata.nextLink'), page.get('@odata.deltaLink')
        if ((nxt is not None and (not isinstance(nxt, str) or not nxt))
                or (delta is not None and (not isinstance(delta, str) or not delta))):
            raise ValueError('Calendar delta page links are malformed') from None
        if (nxt is None) == (delta is None):
            raise ValueError('Calendar delta page must have one continuation') from None
        if nxt is not None:
            _calendar_cursor(nxt, binding)
            if cursor is not None and nxt == cursor:
                raise ValueError('Calendar delta page cursor loop') from None
            link, complete = nxt, False
        else:
            _calendar_cursor(delta, binding)
            link, complete = delta, True
        removed = []
        for row in values:
            if not isinstance(row, dict):
                raise ValueError('Calendar delta page entry is malformed') from None
            if '@removed' in row:
                event_id = _id(row.get('id'))
                if include_evidence:
                    removed.append(event_id)
                continue
            _id(row.get('id'))
            created = row.get('createdDateTime')
            if not isinstance(created, str) or not created:
                raise ValueError('Calendar delta entry time is invalid') from None
            at = datetime.fromisoformat(created.replace('Z', '+00:00'))
            if at.tzinfo is None:
                raise ValueError('Calendar delta entry time is invalid') from None
            # Intentionally not an item: created vs updated is unknowable here.
        result = {'items': [], 'cursor': link, 'complete': complete}
        if include_evidence:
            result['removed'] = removed
        return result

    def delta_notification(self, item, document):
        """Refuse to convert an unproven delta row into a creation reference."""
        raise ValueError('Calendar delta rows are coverage-only; creation is not proven')

    def event_reference(self, notification, document):
        """Stable authenticated creation reference, without a content GET."""
        if not self._immutable_ids(document):
            raise ValueError('Canonical calendar event identity is unavailable')
        event_id = _created_notification_id(notification)
        return dict(event_type=_EVENT_TYPE,
                    provider_event_id=self.event_identity(event_id, document=document))

    @staticmethod
    def event_occurred_at(event):
        """Provider creation timestamp, not event start or local observation time."""
        payload = event.get('payload') if isinstance(event, dict) else None
        value = payload.get('createdDateTime') if isinstance(payload, dict) else None
        if not isinstance(value, str):
            raise ValueError('Provider event time is unavailable')
        at = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if at.tzinfo is None:
            raise ValueError('Provider event time is unavailable')
        return at.astimezone(timezone.utc)

    async def message_event(self, notification, credentials, *, document=None):
        """Read one created event; refuse updated, removed or cancelled content.

        The shared catch-up/route contract names this hook ``message_event``;
        for a calendar source it reads an Outlook ``event`` resource.
        """
        if not self._immutable_ids(document):
            raise ValueError('Canonical calendar event identity is unavailable')
        binding = self.provider_binding(document['provider_binding'])
        event_id = _created_notification_id(notification)
        token = self._token(credentials)
        url = (self.service.base_url + '/users/' + quote(binding['user_id'], safe='')
               + '/events/' + quote(event_id, safe=''))
        response = await self._request(token, url, immutable_ids=True)
        event = (response.get('data')
                 if isinstance(response, dict) and response.get('status') == 'success'
                 else None)
        if not isinstance(event, dict) or event.get('id') != event_id:
            raise ValueError('Calendar event content is unavailable or mismatched')
        if '@removed' in event:
            raise ValueError('Calendar event was removed before content read')
        cancelled = event.get('isCancelled')
        if cancelled is not None:
            if type(cancelled) is not bool:
                raise ValueError('Calendar event content is malformed')
            if cancelled:
                raise ValueError('Calendar event was cancelled before content read')
        all_day = event.get('isAllDay')
        if all_day is not None and type(all_day) is not bool:
            raise ValueError('Calendar event content is malformed')
        for name in ('start', 'end'):
            if name in event:
                _period(event[name])
        kind = event.get('type')
        if kind is not None and kind not in _EVENT_TYPES:
            raise ValueError('Calendar event content is malformed')
        if event.get('seriesMasterId') is not None:
            _id(event['seriesMasterId'])
        created = event.get('createdDateTime')
        if not isinstance(created, str):
            raise ValueError('Calendar event content is malformed')
        at = datetime.fromisoformat(created.replace('Z', '+00:00'))
        if at.tzinfo is None:
            raise ValueError('Calendar event content is malformed')
        fields = ('id', 'subject', 'bodyPreview', 'body', 'start', 'end', 'isAllDay',
                  'isCancelled', 'type', 'seriesMasterId', 'originalStart',
                  'organizer', 'attendees', 'location', 'webLink',
                  'createdDateTime', 'lastModifiedDateTime', 'onlineMeeting')
        payload = {key: event[key] for key in fields if key in event}
        payload['event_id'] = event_id
        return {'event_type': _EVENT_TYPE,
                'provider_event_id': self.event_identity(event_id, document=document),
                'payload': payload}
