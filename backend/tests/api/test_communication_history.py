"""Mocked-Graph and pure-evaluator tests for the history pattern preview."""
from __future__ import annotations

import asyncio
import json
import time
import urllib.parse

import pytest

import core.communication_history as communication_history
from core.communication_history import (
    VerifiedObservation,
    evaluate_greeting_pattern,
    extract_greeting,
)
from core.models import (
    AgentRegistry, CanvasAudit, ChatMessage, ChatSession, ConversationEvent, User,
)
from integrations.outlook_service import OutlookService
from tests.api.test_conversation_learning_native_chat import world  # noqa: F401

PRIVATE = "PRIVATE-BODY-FACT"
PATH = "/api/conversation-learning/history-preview"


def _mailbox(world):
    with world.Session() as db:
        return db.query(User).filter(User.id == world.user).one().email


def _snapshot(world):
    with world.Session() as db:
        agent = db.get(AgentRegistry, world.agent)
        return {
            "agent_config": json.dumps(agent.configuration, sort_keys=True, default=str),
            "agent_status": agent.status,
            "audits": db.query(CanvasAudit).count(),
            "events": db.query(ConversationEvent).count(),
            "messages": db.query(ChatMessage).count(),
            "sessions": db.query(ChatSession).count(),
        }


def _message(mid, thread, *, sent, to, mailbox, body=f"Hi Alex,\n\n{PRIVATE}.\n\n> quoted", cc=(), bcc=(), draft=False, sender=None, from_=None):
    def address(addr, name):
        return {"emailAddress": {"name": name, "address": addr}}

    recipients = [to] if isinstance(to, str) else list(to)
    base = {
        "id": mid,
        "conversationId": thread,
        "changeKey": f"rev-{mid}",
        "sentDateTime": sent,
        "isDraft": draft,
        "sender": address(sender if sender is not None else mailbox, "Synthetic Sender"),
        "from": address(from_ if from_ is not None else mailbox, "Synthetic Sender"),
        "toRecipients": [address(addr, "Client") for addr in recipients],
        "ccRecipients": [address(addr, "Cc") for addr in cc],
        "bccRecipients": [address(addr, "Bcc") for addr in bcc],
    }
    return base, {**base, "uniqueBody": {"contentType": "text", "content": body}}


def _query(endpoint):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(endpoint).query, keep_blank_values=True)


class _Graph:
    def __init__(self, mailbox, rows, details, *, token="token-1", delays=None,
                 detail_delays=None):
        self.me = {"id": "graph-me", "mail": mailbox}
        self.rows = rows
        self.details = details
        self.token = token
        self.tokens = 0
        self.calls = []
        self.detail_ids = []
        self.delays = dict(delays or {})
        self.detail_delays = dict(detail_delays or {})
        self.detail_active = 0
        self.max_detail_active = 0

    def install(self, monkeypatch):
        graph = self

        async def get_token(service, user_id):
            graph.tokens += 1
            delay = graph.delays.get("token", 0)
            if delay:
                await asyncio.sleep(delay)
            return graph.token

        async def request(service, user_id, endpoint, method="GET", data=None,
                          access_token=None, full_url=False, extra_headers=None,
                          allow_redirects=True):
            graph.calls.append({"endpoint": endpoint, "method": method,
                                "token": access_token,
                                "headers": dict(extra_headers or {})})
            path = endpoint.split("?", 1)[0]
            prefix = "/me/mailFolders/sentitems/messages/"
            mid = None
            if path == "/me":
                stage = "me"
            elif path == "/me/mailFolders/sentitems/messages":
                stage = "listing"
            elif path.startswith(prefix):
                stage = "detail"
                mid = urllib.parse.unquote(path[len(prefix):])
            else:
                stage = None
            delay = graph.delays.get(stage, 0) if stage else 0
            if stage == "detail":
                delay = graph.detail_delays.get(mid, delay)
            if delay:
                if stage == "detail":
                    graph.detail_active += 1
                    graph.max_detail_active = max(
                        graph.max_detail_active, graph.detail_active)
                try:
                    await asyncio.sleep(delay)
                finally:
                    if stage == "detail":
                        graph.detail_active -= 1
            if path == "/me":
                return graph.me
            if path == "/me/mailFolders/sentitems/messages":
                return {"value": graph.rows}
            if path.startswith(prefix):
                graph.detail_ids.append(mid)
                detail = graph.details.get(mid)
                if isinstance(detail, Exception):
                    raise detail
                return detail
            return None

        monkeypatch.setattr(OutlookService, "_get_access_token", get_token)
        monkeypatch.setattr(OutlookService, "_make_graph_request", request)
        return graph


def test_history_preview_returns_bounded_suggestion_without_bodies_or_writes(world, monkeypatch):
    mailbox = _mailbox(world)
    recipient = f"client-{world.tenant}@example.com"
    other = f"other-{world.tenant}@example.com"
    rows, details = [], {}
    for i, day in enumerate(("01", "02", "03")):
        mid = f"m/{i}+opaque"
        base, detail = _message(
            mid, f"thread-{i}", sent=f"2026-03-{day}T09:00:00Z",
            to=recipient, mailbox=mailbox)
        rows.append(base)
        details[mid] = detail
    other_base, other_detail = _message(
        "m-other", "thread-other", sent="2026-04-01T09:00:00Z",
        to=other, mailbox=mailbox)
    rows.insert(0, other_base)
    details["m-other"] = other_detail
    graph = _Graph(mailbox, rows, details).install(monkeypatch)
    before = _snapshot(world)

    with world.client() as c:
        token = world.token(world.user)
        response = world.call(c, "post", PATH, token, json={
            "agent_id": world.agent, "recipient": recipient})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert body["reason"] == "repeated_greeting"
    assert body["format_spec"] == {"greeting": "Hi Alex,"}
    assert body["recipient"] == recipient
    assert body["independent_count"] == 3 == len(body["supporting_references"])
    assert body["suggestion_for_review"] is True
    assert body["teaching_grant"] is False
    assert body["source_revision"]
    assert {ref["thread_id"] for ref in body["supporting_references"]} == {
        "thread-0", "thread-1", "thread-2"}
    for ref in body["supporting_references"]:
        assert set(ref) == {"message_id", "revision", "thread_id", "sent_at", "greeting"}
        assert ref["message_id"].startswith("m/")
        assert ref["revision"] == f"rev-{ref['message_id']}"
        assert ref["sent_at"].startswith("2026-03-")
        assert ref["greeting"] == "Hi Alex,"
    assert PRIVATE not in response.text
    assert "Synthetic Sender" not in response.text
    assert "m-other" not in graph.detail_ids
    assert "m/0+opaque" in graph.detail_ids
    assert graph.tokens == 1
    assert all(call["method"] == "GET" for call in graph.calls)
    assert all(call["token"] == "token-1" for call in graph.calls)
    assert all('IdType="ImmutableId"' in call["headers"]["Prefer"]
               and 'outlook.body-content-type="text"' in call["headers"]["Prefer"]
               for call in graph.calls)
    assert _query(graph.calls[0]["endpoint"]) == {"$select": ["id,mail"]}
    assert graph.calls[1]["endpoint"].startswith("/me/mailFolders/sentitems/messages?")
    listing = _query(graph.calls[1]["endpoint"])
    assert listing["$top"] == ["50"]
    assert listing["$orderby"] == ["sentDateTime desc"]
    assert listing["$select"] == [
        "id,conversationId,changeKey,sentDateTime,isDraft,sender,from,"
        "toRecipients,ccRecipients,bccRecipients"]
    detail = next(call for call in graph.calls if "m%2F0%2Bopaque" in call["endpoint"])
    assert detail["endpoint"].startswith(
        "/me/mailFolders/sentitems/messages/m%2F0%2Bopaque?")
    assert _query(detail["endpoint"])["$select"] == [
        "id,conversationId,changeKey,sentDateTime,isDraft,sender,from,"
        "toRecipients,ccRecipients,bccRecipients,uniqueBody"]
    assert _snapshot(world) == before

    with world.client() as c:
        again = world.call(c, "post", PATH, token, json={
            "agent_id": world.agent, "recipient": recipient})
    assert again.json()["source_revision"] == body["source_revision"]
    assert _snapshot(world) == before


def test_history_preview_enforces_authority_validation_and_fails_closed(world, monkeypatch):
    mailbox = _mailbox(world)
    recipient = f"client-{world.tenant}@example.com"
    graph = _Graph(mailbox, [], {}).install(monkeypatch)
    before = _snapshot(world)
    owner = world.token(world.user)
    with world.client() as c:
        anonymous = world.call(c, "post", PATH, json={
            "agent_id": world.agent, "recipient": recipient})
        assert anonymous.status_code in (401, 403)
        foreign = world.call(c, "post", PATH, world.token(world.foreign_user), json={
            "agent_id": world.agent, "recipient": recipient})
        assert foreign.status_code == 404
        inactive = world.call(c, "post", PATH, world.token(world.inactive), json={
            "agent_id": world.agent, "recipient": recipient})
        assert inactive.status_code == 401
        for bad in ("client@example.com, other@example.com",
                    "Client <client@example.com>", "client@example.com ",
                    "not-an-email", "client@example.com\n"):
            response = world.call(c, "post", PATH, owner, json={
                "agent_id": world.agent, "recipient": bad})
            assert response.status_code == 422, bad
        for extra in ({"mailbox": "other@example.com"}, {"messages": []},
                      {"access_token": "client-token"}):
            response = world.call(c, "post", PATH, owner, json={
                "agent_id": world.agent, "recipient": recipient, **extra})
            assert response.status_code == 422, extra
    assert graph.tokens == 0 and graph.calls == []
    assert _snapshot(world) == before

    with world.client() as c:
        graph.token = None
        missing = world.call(c, "post", PATH, owner, json={
            "agent_id": world.agent, "recipient": recipient})
        assert missing.json() == {
            "available": False, "reason": "mailbox_not_connected",
            "teaching_grant": False}
        assert graph.tokens == 1 and graph.calls == []

        graph.token = "tok-live"
        for bad_me in (
            {"id": "graph-me", "mail": f"other-{world.tenant}@example.com"},
            {"id": "", "mail": mailbox},
            {"id": "graph-me", "userPrincipalName": mailbox},
        ):
            graph.me = bad_me
            graph.calls.clear()
            response = world.call(c, "post", PATH, owner, json={
                "agent_id": world.agent, "recipient": recipient})
            expected_me = {"available": False, "reason": "mailbox_mismatch",
                           "teaching_grant": False}
            assert response.status_code == 200 and response.json() == expected_me
            assert [call["endpoint"].split("?")[0] for call in graph.calls] == ["/me"]

        # A same-workspace peer is authorized for the employee, but may not
        # borrow the owner's mailbox: /me mail must equal the signed user's email.
        graph.me = {"id": "graph-me", "mail": mailbox}
        graph.calls.clear()
        peer = world.call(c, "post", PATH, world.token(world.peer), json={
            "agent_id": world.agent, "recipient": recipient})
        assert peer.json()["reason"] == "mailbox_mismatch"
        assert [call["endpoint"].split("?")[0] for call in graph.calls] == ["/me"]

        graph.me = {"id": "graph-me", "mail": mailbox}
        graph.rows = None
        failed = world.call(c, "post", PATH, owner, json={
            "agent_id": world.agent, "recipient": recipient})
        assert failed.status_code == 200
        assert failed.json() == {
            "available": False, "reason": "provider_unavailable",
            "teaching_grant": False}
    assert _snapshot(world) == before


def test_history_preview_skips_other_recipients_and_unverified_evidence(world, monkeypatch):
    mailbox = _mailbox(world)
    recipient = f"client-{world.tenant}@example.com"
    other = f"other-{world.tenant}@example.com"
    rows, details = [], {}

    def add(mid, thread, day, *, listed=None, detail=None, **kwargs):
        base, full = _message(
            mid, thread, sent=f"2026-01-{day:02d}T09:00:00Z",
            to=kwargs.pop("to", recipient), mailbox=mailbox, **kwargs)
        rows.append(base if listed is None else listed(base))
        details[mid] = full if detail is None else detail(full)

    add("good-1", "t-good-1", 1)
    add("good-2", "t-good-2", 2)
    add("quoted-only", "t-quoted", 3, body="> Hi Alex,\n> quoted text is never authored")
    add("stale-detail", "t-stale", 4, detail=lambda d: {**d, "changeKey": "rev-other"})
    add("id-mismatch-detail", "t-id", 5, detail=lambda d: {**d, "id": "different"})
    add("wrong-detail-thread", "t-thread", 6, detail=lambda d: {**d, "conversationId": "t-other"})
    add("wrong-detail-date", "t-date", 7, detail=lambda d: {**d, "sentDateTime": "2026-01-08T09:00:00Z"})
    add("draft-detail", "t-draft-d", 8, detail=lambda d: {**d, "isDraft": True})
    add("from-mismatch-detail", "t-from-d", 9, detail=lambda d: {**d, "from": {"emailAddress": {"address": other}}})
    add("html-detail", "t-html", 10, detail=lambda d: {**d, "uniqueBody": {"contentType": "html", "content": "<p>Hi Alex,</p>"}})
    add("missing-body", "t-missing", 11, detail=lambda d: {k: v for k, v in d.items() if k != "uniqueBody"})
    # List-stage ineligibles: no detail GET may ever be issued for these.
    add("other-recipient", "t-other", 12, to=other)
    add("two-recipients", "t-two", 13, to=(recipient, other))
    add("has-cc", "t-cc", 14, cc=(other,))
    add("has-bcc", "t-bcc", 15, bcc=(other,))
    add("draft-listed", "t-draft-l", 16, draft=True)
    add("wrong-sender", "t-sender", 17, sender=other)
    add("wrong-from", "t-from", 18, from_=other)
    duplicate_base, duplicate_detail = _message(
        "dup-id", "t-dup", sent="2026-01-19T09:00:00Z",
        to=recipient, mailbox=mailbox)
    rows.extend([duplicate_base, {**duplicate_base, "conversationId": "t-dup-2"}])
    details["dup-id"] = duplicate_detail

    graph = _Graph(mailbox, rows, details).install(monkeypatch)
    before = _snapshot(world)
    with world.client() as c:
        response = world.call(c, "post", PATH, world.token(world.user), json={
            "agent_id": world.agent, "recipient": recipient})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is False
    assert body["reason"] == "incomplete_evidence"
    forbidden = {
        "other-recipient", "two-recipients", "has-cc", "has-bcc",
        "draft-listed", "wrong-sender", "wrong-from", "dup-id",
    }
    assert forbidden.isdisjoint(graph.detail_ids), graph.detail_ids
    assert {"good-1", "good-2", "quoted-only", "stale-detail",
            "wrong-detail-date", "missing-body"} <= set(graph.detail_ids)
    assert PRIVATE not in response.text
    assert _snapshot(world) == before


def test_history_preview_delayed_sequential_details_complete_within_server_deadline(
        world, monkeypatch):
    mailbox = _mailbox(world)
    recipient = f"client-{world.tenant}@example.com"
    rows, details = [], {}
    for i, day in enumerate(("01", "02", "03")):
        mid = f"delayed/{i}"
        base, detail = _message(
            mid, f"thread-{i}", sent=f"2026-03-{day}T09:00:00Z",
            to=recipient, mailbox=mailbox)
        rows.append(base)
        details[mid] = detail
    graph = _Graph(
        mailbox, rows, details, delays={"detail": 0.02}).install(monkeypatch)
    with world.client() as c:
        response = world.call(c, "post", PATH, world.token(world.user), json={
            "agent_id": world.agent, "recipient": recipient})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert body["reason"] == "repeated_greeting"
    assert body["format_spec"] == {"greeting": "Hi Alex,"}
    assert graph.detail_ids == ["delayed/0", "delayed/1", "delayed/2"]
    assert graph.max_detail_active == 1
    assert PRIVATE not in response.text


@pytest.mark.parametrize("delayed_stage", ["token", "me", "listing", "detail"])
def test_history_preview_deadline_timeout_returns_safe_no_preview(
        world, monkeypatch, delayed_stage):
    mailbox = _mailbox(world)
    recipient = f"client-{world.tenant}@example.com"
    rows, details = [], {}
    for i, day in enumerate(("01", "02", "03")):
        mid = f"slow/{i}"
        base, detail = _message(
            mid, f"thread-{i}", sent=f"2026-03-{day}T09:00:00Z",
            to=recipient, mailbox=mailbox)
        rows.append(base)
        details[mid] = detail
    graph_options = (
        {"detail_delays": {"slow/2": 5.0}}
        if delayed_stage == "detail"
        else {"delays": {delayed_stage: 5.0}}
    )
    graph = _Graph(
        mailbox, rows, details, **graph_options).install(monkeypatch)
    monkeypatch.setattr(communication_history, "PREVIEW_DEADLINE_SECONDS", 0.05)
    evaluated = []
    real_evaluate = communication_history.evaluate_greeting_pattern

    def spy(*args, **kwargs):
        evaluated.append(True)
        return real_evaluate(*args, **kwargs)

    monkeypatch.setattr(communication_history, "evaluate_greeting_pattern", spy)
    before = _snapshot(world)
    started = time.monotonic()
    with world.client() as c:
        response = world.call(c, "post", PATH, world.token(world.user), json={
            "agent_id": world.agent, "recipient": recipient})
    elapsed = time.monotonic() - started

    assert elapsed < 2.0, f"deadline did not bound {delayed_stage}: {elapsed:.2f}s"
    assert response.status_code == 200
    assert response.json() == {
        "available": False, "reason": "provider_unavailable",
        "teaching_grant": False}
    assert evaluated == []
    assert "Hi Alex," not in response.text
    assert PRIVATE not in response.text
    if delayed_stage == "detail":
        assert graph.detail_ids == ["slow/0", "slow/1"]
        detail_calls = [
            call for call in graph.calls
            if call["endpoint"].startswith("/me/mailFolders/sentitems/messages/")]
        assert len(detail_calls) == 3
    assert _snapshot(world) == before


def _obs(mid, thread, day, greeting="Hi Alex,"):
    return VerifiedObservation(
        message_id=mid, revision=f"r-{mid}", thread_id=thread,
        date=f"2026-01-{day:02d}T10:00:00Z", greeting=greeting)


def _eval(observations, **overrides):
    scope = {"actor_id": "actor-1", "agent_id": "agent-1",
             "recipient": "client@example.com"}
    scope.update(overrides)
    return evaluate_greeting_pattern(observations, **scope)


def test_pure_evaluator_supports_suggestions_and_stable_actor_agent_recipient_revision():
    good = [_obs("m1", "t1", 1), _obs("m2", "t2", 2), _obs("m3", "t3", 3)]
    result = _eval(good)
    assert result["available"] is True
    assert result["format_spec"] == {"greeting": "Hi Alex,"}
    assert result["recipient"] == "client@example.com"
    assert result["independent_count"] == 3
    assert result["supporting_references"] == [
        {"message_id": "m1", "revision": "r-m1", "thread_id": "t1",
         "sent_at": "2026-01-01T10:00:00Z", "greeting": "Hi Alex,"},
        {"message_id": "m2", "revision": "r-m2", "thread_id": "t2",
         "sent_at": "2026-01-02T10:00:00Z", "greeting": "Hi Alex,"},
        {"message_id": "m3", "revision": "r-m3", "thread_id": "t3",
         "sent_at": "2026-01-03T10:00:00Z", "greeting": "Hi Alex,"},
    ]
    assert result["suggestion_for_review"] is True
    assert result["teaching_grant"] is False
    assert result["source_revision"] == _eval(list(reversed(good)))["source_revision"]
    assert result["source_revision"] != _eval(good, actor_id="actor-2")["source_revision"]
    assert result["source_revision"] != _eval(good, agent_id="agent-2")["source_revision"]
    assert result["source_revision"] != _eval(good, recipient="other@example.com")["source_revision"]
    assert result["source_revision"] != _eval(
        good + [_obs("m4", "t4", 4)])["source_revision"]
    # Repeating one conversation is not independent evidence.
    same_thread = [_obs("m1", "t1", 1), _obs("m2", "t1", 2), _obs("m3", "t1", 3)]
    assert _eval(same_thread)["reason"] == "insufficient_independent_conversations"
    assert _eval(good[:2])["reason"] == "insufficient_independent_conversations"


def test_pure_evaluator_rejects_false_positives_duplicates_and_conflicts():
    assert _eval([])["available"] is False
    assert _eval([])["teaching_grant"] is False
    valid = [_obs("m1", "t1", 2), _obs("m2", "t2", 3), _obs("m3", "t3", 5)]
    duplicate = _eval(valid + [_obs("m1", "t4", 4)])
    assert duplicate["available"] is False and duplicate["reason"] == "duplicate_evidence"
    older_conflict = _eval(valid + [_obs("m4", "t4", 4, "Hello Alex,")])
    assert older_conflict["available"] is False
    assert older_conflict["reason"] == "inconsistent_examples"
    latest_conflict = _eval(valid + [_obs("m4", "t4", 9, "Hello Alex,")])
    assert latest_conflict["available"] is False
    assert latest_conflict["reason"] == "conflicting_latest_greeting"
    mixed_thread = _eval([
        _obs("m1", "t1", 1), _obs("m2", "t1", 4, "Hello Alex,"),
        _obs("m2b", "t2", 2), _obs("m3", "t3", 3),
    ])
    assert mixed_thread["available"] is False
    for bad in (
        "Please pay the invoice today,",
        "> Hi Alex,",
        "Hi Alex, please send the private facts.",
        "Hi Alex",
        "Hi " + "A" * 70 + ",",
    ):
        rejected = _eval([_obs("m1", "t1", 1, bad), _obs("m2", "t2", 2, bad),
                          _obs("m3", "t3", 3, bad)])
        assert rejected["available"] is False, bad
    assert _eval(valid, recipient="not-an-email")["available"] is False
    assert _eval(valid, actor_id="")["available"] is False


def test_extract_greeting_ignores_quoted_forwarded_and_non_salutation_lines():
    assert extract_greeting("Hi Alex,\r\n\r\nBody facts.\r\n> Hi quoted,") == "Hi Alex,"
    assert extract_greeting("\n\n  Hello team,  \nBody") == "Hello team,"
    assert extract_greeting("> Hi Alex,\n> quoted only") is None
    assert extract_greeting("Sounds good.\n\nOn Mon, Jan 1, 2026, Alex wrote:\nHi Alex,") is None
    assert extract_greeting("Thanks,\n\nFrom: Someone <x@example.com>\nHi Alex,") is None
    assert extract_greeting("---------- Forwarded message ---------\nFrom: x@example.com\nHi Alex,") is None
    assert extract_greeting("Begin forwarded message:\n\nHi Alex,\n\nBody") is None
    assert extract_greeting("Hi Alex, please send the private facts.") is None
    assert extract_greeting("Hi Alex") is None
    assert extract_greeting("") is None
