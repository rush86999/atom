"""
IDOR through a client-supplied ``user_id`` in user-scoped integration routes
(VCCVD-03040: ``atom-outlook-idor``, ``atom-pdf-memory-idor``,
``atom-supervised-queue-idor``).

The Outlook, PDF-memory and supervised-queue routers authenticate the caller,
then decide WHOSE data to act on from a ``user_id`` the client sends in the
path, query string or body. Each service resolves the owner purely from that
argument — the user's stored OAuth token, a ``user_id`` storage filter, the
queue row's owner — so any signed-in user could name another user's id and

* read, send as, or delete from that user's Outlook mailbox,
* enumerate, read, store into, retag or delete that user's PDF documents,
* list that user's supervised queue, or cancel its entries.

These tests pin the fixed contract at the public route boundary:

- a client ``user_id`` naming anyone but the caller is refused with 403 and
  the service is never invoked (no token lookup, no query, no mutation);
- the caller's own id, and the legacy "me" placeholders (the frontend sends
  ``"current"``), still reach the service as the caller's id;
- a queue entry looked up by id is readable only by its owner;
- the routers stay fully bound: every handler that takes a ``user_id`` goes
  through ``require_own_user_id`` (a structural check, so a new handler
  cannot quietly reintroduce the bug).

Everything here runs in-process: the session user is a dependency override
and every service/transport is a double. No network, no shared database.
"""

import ast
import inspect
import logging
import re
import textwrap
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import integrations.outlook_service as outlook_service_module
from api import supervised_queue_routes as sqr
from core import database as core_database
from core.models import IntegrationToken, QueueStatus
from core.security_dependencies import (
    PLACEHOLDER_USER_IDS,
    require_own_user_id,
)
from integrations import outlook_routes as orr
from integrations.pdf_processing import pdf_memory_routes as pmr

# Two unrelated accounts. Real ids are UUIDs, so the fixtures use UUIDs too.
ATTACKER = "11111111-1111-4111-8111-111111111111"
VICTIM = "22222222-2222-4222-8222-222222222222"

# The public URL base of each router. Only the Outlook router is mounted with
# an app-side prefix (``orr.router`` declares ``prefix=""``); the other two
# carry theirs on the router itself, so the test apps mount them bare.
OUTLOOK = "/api/integrations/outlook"
PDF = "/pdf-memory"
QUEUE_URL = "/api/supervised-queue"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _session_user(user_id: str, role: str = "member"):
    return SimpleNamespace(id=user_id, role=role, status="active")


def _client_for(router, prefix, caller_id, auth_dependency, *, role="member", overrides=None):
    """A test app with ``router`` at its public prefix and the session user
    fixed to ``caller_id``. ``overrides`` maps FastAPI dependencies to
    replacements."""
    app = FastAPI()
    app.include_router(router, prefix=prefix)
    app.dependency_overrides[auth_dependency] = lambda: _session_user(caller_id, role)
    app.dependency_overrides.update(overrides or {})
    return TestClient(app)


def _user_id_passed_to(method_mock):
    """The user id a (doubled) service method was last awaited with."""
    call = method_mock.await_args
    return call.kwargs.get("user_id", call.args[0] if call.args else None)


def _route_id(case):
    method, path = case[:2]
    return f"{method} {path}"


def _routes(*rows):
    """Each row is one (method, path, request kwargs, service method) case,
    passed to the test as a single ``case`` argument."""
    return [pytest.param(row, id=_route_id(row)) for row in rows]


# ---------------------------------------------------------------------------
# The shared binding helper
# ---------------------------------------------------------------------------

class TestRequireOwnUserId:
    def test_empty_or_placeholder_means_the_caller(self):
        user = _session_user(ATTACKER)
        for value in [None, "", *sorted(PLACEHOLDER_USER_IDS - {""})]:
            assert require_own_user_id(value, user) == ATTACKER, value

    def test_own_id_is_returned_unchanged(self):
        assert require_own_user_id(ATTACKER, _session_user(ATTACKER)) == ATTACKER

    @pytest.mark.parametrize("value", [VICTIM, "admin", "0", "root"])
    def test_any_other_id_is_refused_with_403(self, value):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as refused:
            require_own_user_id(value, _session_user(ATTACKER))
        assert refused.value.status_code == 403

        # The refusal must not reflect the probed id back to the client.
        assert VICTIM not in str(refused.value.detail)

    @pytest.mark.parametrize("value", ["Current", "CURRENT", " current ", "current "])
    def test_only_the_exact_legacy_sentinels_are_accepted(self, value):
        """A near-miss placeholder is not "me" — it is an unknown id."""
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as refused:
            require_own_user_id(value, _session_user(ATTACKER))
        assert refused.value.status_code == 403

    def test_ids_are_compared_as_text(self):
        assert require_own_user_id(str(7), SimpleNamespace(id=7)) == 7

    def test_caller_without_an_id_owns_nothing(self):
        """Fail closed: never fall back to the client's value."""
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as refused:
            require_own_user_id(ATTACKER, SimpleNamespace(id=None))
        assert refused.value.status_code == 403

    def test_refusal_is_logged_for_audit(self, caplog):
        from fastapi import HTTPException

        user = _session_user(ATTACKER)
        with caplog.at_level(logging.WARNING, logger="core.security_dependencies"):
            with pytest.raises(HTTPException):
                require_own_user_id(VICTIM, user)
        record = next(r for r in caplog.records if "Refused cross-user access" in r.message)
        assert ATTACKER in record.getMessage()
        assert VICTIM in record.getMessage()

    def test_control_characters_in_a_probed_id_cannot_forge_log_lines(self, caplog):
        from fastapi import HTTPException

        with caplog.at_level(logging.WARNING, logger="core.security_dependencies"):
            with pytest.raises(HTTPException):
                require_own_user_id("x\nINFO forged audit line", _session_user(ATTACKER))
        forged = [r for r in caplog.records if "forged audit line" in r.message]
        assert len(forged) == 1  # only the one refusal record, never a second line


# ---------------------------------------------------------------------------
# Outlook: every per-user route
# ---------------------------------------------------------------------------

_OUTLOOK_LIST_METHODS = (
    "get_user_emails", "get_calendar_events", "get_user_contacts",
    "get_user_tasks", "get_unread_emails", "search_emails",
)
_OUTLOOK_ITEM_METHODS = (
    "send_email", "create_draft_email", "create_calendar_event",
    "create_contact", "create_task",
)


def _fake_outlook_service():
    """A double of the route's module-level service whose every method is
    an awaitable that reports success."""
    service = Mock()
    for name in _OUTLOOK_LIST_METHODS:
        setattr(service, name, AsyncMock(return_value=[]))
    for name in _OUTLOOK_ITEM_METHODS:
        setattr(service, name, AsyncMock(return_value={"id": "ok"}))
    service.get_email_by_id = AsyncMock(return_value={"id": "ok"})
    service.delete_email = AsyncMock(return_value=True)
    service.get_user_profile = AsyncMock(return_value={"id": "ok", "mail": "a@example.test"})
    return service


# ``user_id`` in the JSON body (pydantic request models).
_OUTLOOK_BODY_ROUTES = _routes(
    ("POST", "/emails", {"folder": "inbox"}, "get_user_emails"),
    ("POST", "/emails/send", {"to_recipients": ["b@example.test"], "subject": "s", "body": "b"}, "send_email"),
    ("POST", "/emails/draft", {"to_recipients": ["b@example.test"], "subject": "s", "body": "b"}, "create_draft_email"),
    ("POST", "/calendar/events", {}, "get_calendar_events"),
    ("POST", "/events", {}, "get_calendar_events"),
    ("POST", "/calendar/events/create", {"subject": "s"}, "create_calendar_event"),
    ("POST", "/contacts", {}, "get_user_contacts"),
    ("POST", "/contacts/create", {"display_name": "N"}, "create_contact"),
    ("POST", "/tasks", {}, "get_user_tasks"),
    ("POST", "/tasks/create", {"subject": "s"}, "create_task"),
    ("POST", "/search", {"query": "q"}, "search_emails"),
    ("POST", "/profile", {}, "get_user_profile"),
)

# ``user_id`` in the query string.
_OUTLOOK_QUERY_ROUTES = _routes(
    ("GET", "/emails/unread", {}, "get_unread_emails"),
    ("GET", "/emails/m-1", {}, "get_email_by_id"),
    ("DELETE", "/emails/m-1", {}, "delete_email"),
    ("GET", "/profile", {}, "get_user_profile"),
)


def _outlook_client(monkeypatch, caller_id, service):
    monkeypatch.setattr(orr, "outlook_service", service)
    return _client_for(orr.router, OUTLOOK, caller_id, orr.get_current_user)


class TestOutlookBodyUserId:
    @pytest.mark.parametrize("case", _OUTLOOK_BODY_ROUTES)
    def test_naming_another_user_is_refused_before_the_service_runs(self, monkeypatch, case):
        method, path, fields, _ = case
        service = _fake_outlook_service()
        client = _outlook_client(monkeypatch, ATTACKER, service)

        response = client.request(method, OUTLOOK + path, json={"user_id": VICTIM, **fields})

        assert response.status_code == 403, response.text
        assert VICTIM not in response.text
        assert service.mock_calls == [], "no mailbox may be touched for a refused caller"

    @pytest.mark.parametrize("case", _OUTLOOK_BODY_ROUTES)
    def test_own_id_reaches_the_service_as_the_caller(self, monkeypatch, case):
        method, path, fields, service_method = case
        service = _fake_outlook_service()
        client = _outlook_client(monkeypatch, ATTACKER, service)

        response = client.request(method, OUTLOOK + path, json={"user_id": ATTACKER, **fields})

        assert response.status_code == 200, response.text
        assert _user_id_passed_to(getattr(service, service_method)) == ATTACKER

    @pytest.mark.parametrize("case", _OUTLOOK_BODY_ROUTES)
    @pytest.mark.parametrize("placeholder", sorted(PLACEHOLDER_USER_IDS))
    def test_placeholder_means_the_caller_not_a_default_account(self, monkeypatch, case, placeholder):
        """The frontend posts ``user_id: "current"``. That used to be safe by
        accident and unsafe for every non-placeholder value; now both resolve
        to the signed-in user."""
        method, path, fields, service_method = case
        service = _fake_outlook_service()
        client = _outlook_client(monkeypatch, ATTACKER, service)

        response = client.request(method, OUTLOOK + path, json={"user_id": placeholder, **fields})

        assert response.status_code == 200, response.text
        assert _user_id_passed_to(getattr(service, service_method)) == ATTACKER


class TestOutlookQueryUserId:
    @pytest.mark.parametrize("case", _OUTLOOK_QUERY_ROUTES)
    def test_naming_another_user_is_refused_before_the_service_runs(self, monkeypatch, case):
        method, path = case[:2]
        service = _fake_outlook_service()
        client = _outlook_client(monkeypatch, ATTACKER, service)

        response = client.request(method, OUTLOOK + path, params={"user_id": VICTIM})

        assert response.status_code == 403, response.text
        assert service.mock_calls == []

    @pytest.mark.parametrize("case", _OUTLOOK_QUERY_ROUTES)
    def test_own_id_reaches_the_service_as_the_caller(self, monkeypatch, case):
        method, path, _, service_method = case
        service = _fake_outlook_service()
        client = _outlook_client(monkeypatch, ATTACKER, service)

        response = client.request(method, OUTLOOK + path, params={"user_id": ATTACKER})

        assert response.status_code == 200, response.text
        assert _user_id_passed_to(getattr(service, service_method)) == ATTACKER


# The faithful reproduction: the real route, the real route-level service
# singleton, the real token lookup over seeded token rows — only the outbound
# Graph transport is doubled, so the test can see whose credential would leave
# the process.

class _FakeGraphResponse:
    def __init__(self, status, payload):
        self.status, self._payload = status, payload

    async def json(self):
        return self._payload

    async def text(self):
        return ""


class _FakeGraphContext:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *exc):
        return False


class _FakeGraphSession:
    def __init__(self, sent):
        self._sent = sent

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def _send(self, method, status, payload):
        def request(url, headers=None, **_kwargs):
            self._sent.append((method, url, dict(headers or {})))
            return _FakeGraphContext(_FakeGraphResponse(status, payload))
        return request

    def get(self, url, **kwargs):
        return self._send("GET", 200, {"id": "m", "subject": "private"})(url, **kwargs)

    def delete(self, url, **kwargs):
        return self._send("DELETE", 204, None)(url, **kwargs)

    def post(self, url, **kwargs):
        return self._send("POST", 202, None)(url, **kwargs)

    def patch(self, url, **kwargs):
        return self._send("PATCH", 200, {})(url, **kwargs)


@pytest.fixture
def graph(monkeypatch):
    """Every request that would be sent to Microsoft Graph, in order."""
    sent = []
    monkeypatch.setattr(
        outlook_service_module.aiohttp, "ClientSession",
        lambda **_kwargs: _FakeGraphSession(sent),
    )
    return sent


@pytest.fixture
def token_store(monkeypatch):
    """A private in-memory ``integration_tokens`` table. The service resolves
    ``get_db_session`` at call time, so its lookup runs unchanged against it."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    IntegrationToken.__table__.create(engine)
    factory = sessionmaker(bind=engine)

    @contextmanager
    def _session():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr(core_database, "get_db_session", _session)
    return engine


def _connect_outlook(engine, user_id, token):
    with engine.begin() as connection:
        connection.execute(
            IntegrationToken.__table__.insert().values(
                id=f"tok-{user_id[:8]}", tenant_id="t1", user_id=user_id,
                provider="outlook", access_token=token, status="active",
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )


class TestOutlookRealTokenResolution:
    def test_control_own_request_carries_the_callers_token(self, graph, token_store):
        """Proves the harness exercises the real lookup: a self-scoped read
        resolves the caller's row and sends the caller's credential."""
        _connect_outlook(token_store, ATTACKER, "token-attacker")
        client = _client_for(orr.router, OUTLOOK, ATTACKER, orr.get_current_user)

        response = client.get(f"{OUTLOOK}/emails/m-own", params={"user_id": ATTACKER})

        assert response.status_code == 200, response.text
        assert response.json()["data"]["id"] == "m"
        base = outlook_service_module.GRAPH_API_BASE
        assert [(m, u) for m, u, _ in graph] == [("GET", f"{base}/me/messages/m-own")]
        assert graph[0][2]["Authorization"] == "Bearer token-attacker"

    def test_victims_mail_is_not_read_with_the_victims_token(self, graph, token_store):
        """The reported PoC: as user A, ``GET /emails/<id>?user_id=<B>`` used
        to call Graph with B's access token and return B's message."""
        _connect_outlook(token_store, ATTACKER, "token-attacker")
        _connect_outlook(token_store, VICTIM, "token-victim")
        client = _client_for(orr.router, OUTLOOK, ATTACKER, orr.get_current_user)

        response = client.get(f"{OUTLOOK}/emails/m-victim", params={"user_id": VICTIM})

        assert response.status_code == 403, response.text
        assert graph == [], "no Graph request may leave for a refused caller"

    def test_victims_unread_list_is_not_returned(self, graph, token_store):
        _connect_outlook(token_store, ATTACKER, "token-attacker")
        _connect_outlook(token_store, VICTIM, "token-victim")
        client = _client_for(orr.router, OUTLOOK, ATTACKER, orr.get_current_user)

        response = client.get(f"{OUTLOOK}/emails/unread", params={"user_id": VICTIM})

        assert response.status_code == 403, response.text
        assert graph == []

    def test_victims_mail_is_not_deleted(self, graph, token_store):
        """Beyond the report: DELETE is the same bypass with an irreversible
        effect on the victim's real mailbox."""
        _connect_outlook(token_store, ATTACKER, "token-attacker")
        _connect_outlook(token_store, VICTIM, "token-victim")
        client = _client_for(orr.router, OUTLOOK, ATTACKER, orr.get_current_user)

        response = client.delete(f"{OUTLOOK}/emails/m-victim", params={"user_id": VICTIM})

        assert response.status_code == 403, response.text
        assert graph == []

    def test_mail_is_not_sent_as_the_victim(self, graph, token_store):
        """Beyond the report: ``/emails/send`` takes ``user_id`` in the body,
        so the same bypass sent mail from the victim's mailbox."""
        _connect_outlook(token_store, ATTACKER, "token-attacker")
        _connect_outlook(token_store, VICTIM, "token-victim")
        client = _client_for(orr.router, OUTLOOK, ATTACKER, orr.get_current_user)

        response = client.post(
            f"{OUTLOOK}/emails/send",
            json={"user_id": VICTIM, "to_recipients": ["c@example.test"],
                  "subject": "from B", "body": "sent by A"},
        )

        assert response.status_code == 403, response.text
        assert graph == []


# ---------------------------------------------------------------------------
# PDF memory: every per-user route
# ---------------------------------------------------------------------------

_PDF_METHODS = {
    "store_processed_pdf": {"success": True},
    "search_pdfs": [],
    "get_document": {"doc_id": "d-1"},
    "delete_document": {"success": True},
    "get_user_document_stats": {"total": 1},
    "list_documents": {"success": True, "limit": 50, "offset": 0, "total": 0, "documents": []},
    "update_document_tags": {"success": True, "tags": ["a"]},
    "get_document_tags": {"success": True, "tags": [], "count": 0},
    "delete_document_tags": {"success": True, "deleted_tags": [], "deleted_count": 0, "remaining_tags": []},
    "search_by_tags": {"success": True, "count": 0, "documents": []},
}


def _pdf_client(service):
    return _client_for(
        pmr.router, "", ATTACKER, pmr.get_current_user,
        overrides={pmr.get_pdf_memory_service: lambda: service},
    )


def _fake_pdf_service():
    return Mock(**{name: AsyncMock(return_value=result) for name, result in _PDF_METHODS.items()})


_STORE = {"json": {"processing_result": {"text": "private"}}}
_TAGS = {"json": ["a"]}

_PDF_QUERY_ROUTES = _routes(
    ("POST", "/store", dict(_STORE, params={"user_id": "{u}"}), "store_processed_pdf"),
    ("GET", "/search", {"params": {"user_id": "{u}", "query": "q"}}, "search_pdfs"),
    ("GET", "/documents/d-1", {"params": {"user_id": "{u}"}}, "get_document"),
    ("DELETE", "/documents/d-1", {"params": {"user_id": "{u}"}}, "delete_document"),
    ("POST", "/documents/d-1/tags", {"json": _TAGS["json"], "params": {"user_id": "{u}"}}, "update_document_tags"),
    ("GET", "/documents/d-1/tags", {"params": {"user_id": "{u}"}}, "get_document_tags"),
    ("DELETE", "/documents/d-1/tags", {"json": _TAGS["json"], "params": {"user_id": "{u}"}}, "delete_document_tags"),
)

# ``user_id`` as a path segment.
_PDF_PATH_ROUTES = _routes(
    ("GET", "/users/{u}/stats", {}, "get_user_document_stats"),
    ("GET", "/users/{u}/documents", {}, "list_documents"),
    ("GET", "/users/{u}/documents/search", {"params": {"tags": "a"}}, "search_by_tags"),
)

_PDF_ALL_ROUTES = [*_PDF_QUERY_ROUTES, *_PDF_PATH_ROUTES]


def _pdf_request(client, case, user_id):
    method, path, kwargs, _ = case
    kwargs = dict(kwargs)
    if "params" in kwargs:
        kwargs["params"] = {k: v.format(u=user_id) for k, v in kwargs["params"].items()}
    return client.request(method, PDF + path.format(u=user_id), **kwargs)


class TestPdfMemoryUserId:
    @pytest.mark.parametrize("case", _PDF_ALL_ROUTES)
    def test_naming_another_user_is_refused_before_the_service_runs(self, case):
        """The reported PoC (list, read, delete, stats, tags) plus the two
        routes the report did not name: ``/store`` writes INTO another user's
        memory and ``/search`` reads chunks out of it."""
        service = _fake_pdf_service()
        client = _pdf_client(service)

        response = _pdf_request(client, case, VICTIM)

        assert response.status_code == 403, response.text
        assert VICTIM not in response.text
        assert service.mock_calls == [], "no document may be touched for a refused caller"

    @pytest.mark.parametrize("case", _PDF_ALL_ROUTES)
    def test_own_id_reaches_the_service_as_the_caller(self, case):
        _, _, _, service_method = case
        service = _fake_pdf_service()
        client = _pdf_client(service)

        response = _pdf_request(client, case, ATTACKER)

        assert response.status_code == 200, response.text
        assert _user_id_passed_to(getattr(service, service_method)) == ATTACKER


# ---------------------------------------------------------------------------
# Supervised queue
# ---------------------------------------------------------------------------

def _entry(owner_id, entry_id="q-1"):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=entry_id, agent_id="agent-1", user_id=owner_id, trigger_type="scheduled",
        status=QueueStatus.pending, priority=5, attempts=0,
        expires_at=now + timedelta(hours=1), execution_result=None, last_error=None,
        created_at=now, updated_at=now,
    )


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def filter(self, *_args, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def first(self):
        return self._result


def _fake_db(rows):
    """``db.query(Model)`` resolves to the row registered under the model's
    class name, so ``_require_supervisor`` and the by-id lookups are the real
    code against a tiny stand-in."""
    db = Mock()
    db.query = lambda model: _FakeQuery(rows.get(model.__name__))
    return db


def _queue_client(caller_id, *, role="member", db=None, service=None, monkeypatch=None):
    overrides = {sqr.get_db: lambda: db if db is not None else _fake_db({})}
    if service is not None:
        monkeypatch.setattr(sqr, "SupervisedQueueService", lambda _db: service)
    return _client_for(
        sqr.router, "", caller_id, sqr.get_current_user, role=role, overrides=overrides,
    )


def _fake_queue_service():
    service = Mock()
    service.get_user_queue = AsyncMock(return_value=[])
    service.cancel_queue_entry = AsyncMock(return_value=True)
    service.get_queue_stats = AsyncMock(return_value={
        "pending": 0, "executing": 0, "completed": 0, "failed": 0, "cancelled": 0, "total": 0,
    })
    return service


class TestSupervisedQueueUserId:
    def test_listing_another_users_queue_is_refused(self, monkeypatch):
        """The reported PoC: ``GET /api/supervised-queue/users/<B>`` as A."""
        service = _fake_queue_service()
        client = _queue_client(ATTACKER, service=service, monkeypatch=monkeypatch)

        response = client.get(f"{QUEUE_URL}/users/{VICTIM}")

        assert response.status_code == 403, response.text
        assert service.mock_calls == []

    def test_own_queue_is_listed_for_the_caller(self, monkeypatch):
        service = _fake_queue_service()
        client = _queue_client(ATTACKER, service=service, monkeypatch=monkeypatch)

        response = client.get(f"{QUEUE_URL}/users/{ATTACKER}")

        assert response.status_code == 200, response.text
        assert service.get_user_queue.await_args.args == (ATTACKER, None)

    def test_authorization_precedes_input_validation(self, monkeypatch):
        """An invalid status filter used to be a 400 for anyone; a caller
        naming another user is refused before that filter is even parsed."""
        service = _fake_queue_service()
        client = _queue_client(ATTACKER, service=service, monkeypatch=monkeypatch)

        response = client.get(f"{QUEUE_URL}/users/{VICTIM}", params={"status": "not-a-status"})

        assert response.status_code == 403, response.text
        assert service.mock_calls == []

    def test_stats_stay_clamped_to_the_caller(self, monkeypatch):
        """The one sibling that was already safe; pin it so it cannot regress."""
        service = _fake_queue_service()
        client = _queue_client(ATTACKER, service=service, monkeypatch=monkeypatch)

        response = client.get(f"{QUEUE_URL}/stats", params={"user_id": VICTIM})

        assert response.status_code == 200, response.text
        assert service.get_queue_stats.await_args.args == (ATTACKER,)


class TestSupervisedQueueEntryById:
    def test_another_users_entry_is_refused(self):
        """Beyond the report: ``GET /{queue_id}`` had no ownership check at
        all and returned exactly the fields ``/users/{user_id}`` exposes."""
        client = _queue_client(ATTACKER, db=_fake_db({"SupervisedExecutionQueue": _entry(VICTIM)}))

        response = client.get(f"{QUEUE_URL}/q-1")

        assert response.status_code == 403, response.text
        assert "agent-1" not in response.text and VICTIM not in response.text

    def test_own_entry_is_returned(self):
        client = _queue_client(ATTACKER, db=_fake_db({"SupervisedExecutionQueue": _entry(ATTACKER)}))

        response = client.get(f"{QUEUE_URL}/q-1")

        assert response.status_code == 200, response.text
        assert response.json()["user_id"] == ATTACKER

    def test_missing_entry_is_still_404(self):
        client = _queue_client(ATTACKER, db=_fake_db({}))

        response = client.get(f"{QUEUE_URL}/nope")

        assert response.status_code == 404, response.text


class TestSupervisedQueueCancel:
    def _supervisor_db(self):
        # _require_supervisor re-reads the caller's role from the DB.
        return _fake_db({"User": _session_user(ATTACKER, "team_lead")})

    def test_cancelling_with_another_users_id_is_refused(self, monkeypatch):
        """Beyond the report: the service checks ownership against the id the
        route hands it, so a team_lead naming the victim cancelled the
        victim's entry."""
        service = _fake_queue_service()
        client = _queue_client(
            ATTACKER, role="team_lead", db=self._supervisor_db(),
            service=service, monkeypatch=monkeypatch,
        )

        response = client.delete(f"{QUEUE_URL}/q-victim", params={"user_id": VICTIM})

        assert response.status_code == 403, response.text
        assert service.mock_calls == []

    def test_own_cancel_passes_the_callers_id_to_the_service(self, monkeypatch):
        service = _fake_queue_service()
        client = _queue_client(
            ATTACKER, role="team_lead", db=self._supervisor_db(),
            service=service, monkeypatch=monkeypatch,
        )

        response = client.delete(f"{QUEUE_URL}/q-own", params={"user_id": ATTACKER})

        assert response.status_code == 200, response.text
        assert service.cancel_queue_entry.await_args.args == ("q-own", ATTACKER)

    def test_role_gate_still_applies_to_own_cancels(self, monkeypatch):
        service = _fake_queue_service()
        client = _queue_client(
            ATTACKER, role="member", db=_fake_db({"User": _session_user(ATTACKER, "member")}),
            service=service, monkeypatch=monkeypatch,
        )

        response = client.delete(f"{QUEUE_URL}/q-own", params={"user_id": ATTACKER})

        assert response.status_code == 403, response.text
        assert service.mock_calls == []


# ---------------------------------------------------------------------------
# Structural guard: the routers stay fully bound
# ---------------------------------------------------------------------------

BINDING_HELPER = "require_own_user_id"
CALLER = "current_user"


def _route_handlers(tree):
    """AST node of every handler function in a router module's tree, by name."""
    handlers = {}
    for node in ast.walk(tree):
        is_route = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
            isinstance(d, ast.Call)
            and isinstance(d.func, ast.Attribute)
            and isinstance(d.func.value, ast.Name)
            and d.func.value.id == "router"
            for d in node.decorator_list
        )
        if is_route:
            handlers[node.name] = node
    return handlers


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _body_models_with_user_id(tree):
    """In-module pydantic models that carry a ``user_id`` field."""
    return {
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and any("BaseModel" in ast.unparse(base) for base in node.bases)
        and any(
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "user_id"
            for stmt in node.body
        )
    }


def _client_user_id_sources(fn, body_models):
    """How a client hands this handler a user id: ``user_id`` parameters and
    ``<body model>.user_id`` attributes."""
    params = {
        arg.arg: (ast.unparse(arg.annotation) if arg.annotation else "")
        for arg in fn.args.args + fn.args.kwonlyargs
    }
    names = {p for p in params if p == "user_id" or p.endswith("_user_id")}
    attrs = {f"{p}.user_id" for p, annotation in params.items()
             if annotation.split("[")[0].strip() in body_models}
    return names, attrs


def _mentions(text, names):
    return any(re.search(rf"\b{re.escape(name)}\b", text) for name in names)


def _is_id_expression(node):
    """An expression that still IS a user id (or a choice between ids): a
    name, an attribute, a conditional/boolean combination of those, or
    ``str()`` of one. A service's return value, a dict or an f-string that
    merely mentions an id is data, and does not carry the taint."""
    if isinstance(node, (ast.Name, ast.Attribute)):
        return True
    if isinstance(node, ast.IfExp):
        return _is_id_expression(node.body) or _is_id_expression(node.orelse)
    if isinstance(node, ast.BoolOp):
        return True
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str"
            and len(node.args) == 1):
        return _is_id_expression(node.args[0])
    return False


def unbound_user_id_forwards(tree):
    """Route handlers that hand some call a user id the client supplied
    without first binding it to the caller: ``{handler: line}``.

    A name counts as bound once the handler assigns it from
    ``require_own_user_id`` or from the caller's own id (``current_user.id``).
    Every other way a client id reaches a call argument -- a service, a query,
    a helper that assumes an already-bound id -- is reported. Naming
    ``current_user`` for any other purpose (logging it, gating on a role)
    does not count.

    This is a structural check, not a proof: it cannot tell a correct
    comparison from a wrong one, it follows an id only through id-like
    expressions (not through strings or containers), and the behavioural
    tests above cover the real routes. It is what stops a NEW handler from
    reopening VCCVD-03040.
    """
    body_models = _body_models_with_user_id(tree)
    findings = {}
    for handler, fn in _route_handlers(tree).items():
        client_names, client_attrs = _client_user_id_sources(fn, body_models)
        if not client_names and not client_attrs:
            continue

        bound, tainted = set(), set(client_names)
        assignments = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)]
        for _ in range(len(assignments) + 1):  # propagate along chains
            for assign in assignments:
                targets = {t.id for t in assign.targets if isinstance(t, ast.Name)}
                text = ast.unparse(assign.value)
                touches_client = _mentions(text, client_names | tainted | client_attrs)
                is_binding_call = (
                    isinstance(assign.value, ast.Call)
                    and isinstance(assign.value.func, ast.Name)
                    and assign.value.func.id == BINDING_HELPER
                )
                if is_binding_call:
                    bound |= targets
                elif not touches_client and re.search(rf"\b{CALLER}\.id\b", text):
                    bound |= targets
                elif touches_client and _is_id_expression(assign.value):
                    tainted |= targets

        unbound_names = (client_names | tainted) - bound
        for statement in fn.body:  # not decorators, defaults or annotations
            for call in ast.walk(statement):
                if not isinstance(call, ast.Call):
                    continue
                if isinstance(call.func, ast.Name) and call.func.id == BINDING_HELPER:
                    continue
                args = list(call.args) + [keyword.value for keyword in call.keywords]
                if any(
                    (isinstance(arg, ast.Name) and arg.id in unbound_names)
                    or (isinstance(arg, ast.Attribute) and ast.unparse(arg) in client_attrs)
                    for arg in args
                ):
                    findings[handler] = call.lineno
    return findings


def _tree(source):
    return ast.parse(textwrap.dedent(source))


_GUARD_CASES = [
    pytest.param(
        """
        class EmailListRequest(BaseModel):
            user_id: str

        @router.post("/emails")
        async def list_emails(request: EmailListRequest, current_user=Depends(get_current_user)):
            user_id = current_user.id if not request.user_id else request.user_id
            emails = await outlook_service.get_user_emails(user_id=user_id)
        """,
        {"list_emails"},
        id="names the caller, still forwards the client id (the Outlook bug)",
    ),
    pytest.param(
        """
        @router.get("/documents/{doc_id}")
        async def get_document(doc_id: str, user_id: str, current_user=Depends(get_current_user)):
            user_id = require_own_user_id(user_id, current_user)
            result = await service.get_document(user_id=user_id, doc_id=doc_id)
            raise HTTPException(status_code=404, detail=result.get("error", ""))
        """,
        set(),
        id="data a service returned is not itself an id",
    ),
    pytest.param(
        """
        @router.get("/documents/{doc_id}")
        async def get_document(doc_id: str, user_id: str, current_user=Depends(get_current_user)):
            logger.info("caller %s", current_user.id)
            return await service.get_document(user_id=user_id, doc_id=doc_id)
        """,
        {"get_document"},
        id="only logs the caller",
    ),
    pytest.param(
        """
        @router.get("/documents/{doc_id}")
        async def get_document(doc_id: str, user_id: str, current_user=Depends(get_current_user)):
            owner = user_id or current_user.id
            return await service.get_document(user_id=owner, doc_id=doc_id)
        """,
        {"get_document"},
        id="falls back to the caller but keeps a client id",
    ),
    pytest.param(
        """
        @router.get("/documents/{doc_id}")
        async def get_document(doc_id: str, user_id: str, current_user=Depends(get_current_user)):
            user_id = require_own_user_id(user_id, current_user)
            return await service.get_document(user_id=user_id, doc_id=doc_id)
        """,
        set(),
        id="bound through require_own_user_id",
    ),
    pytest.param(
        """
        @router.get("/stats")
        async def get_queue_stats(user_id: Optional[str] = Query(None), current_user=Depends(get_current_user)):
            if user_id and user_id != current_user.id:
                user_id = current_user.id
            return await service.get_queue_stats(user_id)
        """,
        set(),
        id="clamped to the caller",
    ),
    pytest.param(
        """
        @router.get("/health")
        async def health(current_user=Depends(get_current_user)):
            return {"ok": True}
        """,
        set(),
        id="no client user id at all",
    ),
]


@pytest.mark.parametrize("source,expected", _GUARD_CASES)
def test_guard_detects_an_unbound_client_user_id(source, expected):
    assert set(unbound_user_id_forwards(_tree(source))) == expected


@pytest.mark.parametrize("module", [pmr, orr, sqr], ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_no_handler_forwards_a_client_user_id_without_binding_it(module):
    """Every handler of all three routers, judged by what reaches a call --
    not by whether the handler happens to name the caller."""
    findings = unbound_user_id_forwards(ast.parse(inspect.getsource(module)))
    assert findings == {}, f"handlers forward an unbound client user_id: {findings}"


def test_queue_entry_lookup_is_owner_checked():
    node = _route_handlers(ast.parse(inspect.getsource(sqr)))["get_queue_entry"]
    assert "_require_queue_owner" in _names(node)
