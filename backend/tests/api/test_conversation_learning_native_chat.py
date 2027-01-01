"""Real scratch SQL + JWT tests for native-chat conversation learning."""
from __future__ import annotations

import datetime
import inspect
import json
import tempfile
import uuid
from functools import lru_cache
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.conversation_learning_routes import (
    CommunicationGuidanceExtraction, router,
)
from core.auth import create_access_token
from core.database import Base, get_db
from core.models import (
    AgentRegistry, Canvas, CanvasAudit, ChatMessage, ChatSession,
    ConversationEvent, Tenant, User, Workspace,
)


@lru_cache(maxsize=1)
def _blank_learn_db():
    with tempfile.TemporaryDirectory(prefix="learn-schema-") as directory:
        path = Path(directory) / "blank.db"
        engine = create_engine(f"sqlite:///{path}")
        try:
            Base.metadata.create_all(engine)
        finally:
            engine.dispose()
        return path.read_bytes()


class World:
    def __init__(self, tmp_path):
        path = tmp_path / "learn.db"
        if not path.exists():
            path.write_bytes(_blank_learn_db())
        self.engine = create_engine(
            f"sqlite:///{path}",
            connect_args={"check_same_thread": False},
        )
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        s = uuid.uuid4().hex[:8]
        self.tenant = f"tenant-{s}"
        self.ws = f"ws-{s}"
        self.user = f"user-{s}"
        self.foreign_tenant = f"tenant-f-{s}"
        self.foreign_ws = f"ws-f-{s}"
        self.foreign_user = f"user-f-{s}"
        self.peer = f"user-p-{s}"
        self.inactive = f"user-i-{s}"
        self.chat = f"chat-{s}"
        self.foreign_chat = f"chat-f-{s}"
        self.email = f"email-{s}"
        self.collision_email = self.chat
        self.collision_email_msg = f"ce-{s}"
        self.user_msg = f"m-user-{s}"
        self.assistant_msg = f"m-assistant-{s}"
        self.system_msg = f"m-system-{s}"
        self.agent = f"agent-{s}"
        now = datetime.datetime.now(datetime.timezone.utc)
        t_user = now
        t_assistant = now + datetime.timedelta(seconds=1)
        t_system = now + datetime.timedelta(seconds=2)
        with self.Session() as db:
            db.add(Tenant(id=self.tenant, name="T", subdomain=f"t-{s}",
                          edition="personal", is_active=True))
            db.add(Workspace(id=self.ws, name="W", tenant_id=self.tenant))
            db.add(Tenant(id=self.foreign_tenant, name="F", subdomain=f"f-{s}",
                          edition="personal", is_active=True))
            db.add(Workspace(id=self.foreign_ws, name="FW", tenant_id=self.foreign_tenant))
            db.add_all([
                User(id=self.user, tenant_id=self.tenant, email=f"u-{s}@example.com",
                     first_name="U", last_name="Ser", role="member", status="active",
                     workspace_id=self.ws, is_active=True),
                User(id=self.foreign_user, tenant_id=self.foreign_tenant,
                     email=f"f-{s}@example.com", first_name="F", last_name="User",
                     role="member", status="active", workspace_id=self.foreign_ws,
                     is_active=True),
                User(id=self.peer, tenant_id=self.tenant,
                     email=f"p-{s}@example.com", first_name="P", last_name="Peer",
                     role="member", status="active", workspace_id=self.ws,
                     is_active=True),
                User(id=self.inactive, tenant_id=self.tenant,
                     email=f"i-{s}@example.com", first_name="I", last_name="User",
                     role="member", status="inactive", workspace_id=self.ws,
                     is_active=False),
            ])
            db.add(AgentRegistry(
                id=self.agent, name="Pricing Agent", category="finance",
                role="agent", type="personal", capabilities=[], module_path="core.generic_agent",
                class_name="GenericAgent", user_id=self.user, workspace_id=self.ws,
                tenant_id=self.tenant, status="autonomous", enabled=True,
            ))
            db.flush()
            db.add_all([
                ChatSession(id=self.chat, user_id=self.user, title="Pricing chat",
                            message_count=3, created_at=now, updated_at=now),
                ChatSession(id=self.foreign_chat, user_id=self.foreign_user,
                            title="Foreign chat", message_count=1,
                            created_at=now, updated_at=now),
            ])
            db.add_all([
                ChatMessage(id=self.user_msg, conversation_id=self.chat,
                            tenant_id=self.tenant, role="user",
                            content="Always apply the 10% annual-prepay exception.",
                            created_at=t_user),
                ChatMessage(id=self.assistant_msg, conversation_id=self.chat,
                            tenant_id=self.tenant, role="assistant",
                            content="Understood, I will apply it.",
                            created_at=t_assistant),
                ChatMessage(id=self.system_msg, conversation_id=self.chat,
                            tenant_id=self.tenant, role="system",
                            content="tool_result: discount=10",
                            created_at=t_system),
                ChatMessage(id=f"m-f-{s}", conversation_id=self.foreign_chat,
                            tenant_id=self.foreign_tenant, role="user",
                            content="Foreign secret", created_at=now),
            ])
            canvas = Canvas(id=f"c-{s}", tenant_id=self.tenant, workspace_id=self.ws,
                            created_by=self.user, name="Email", canvas_type="email",
                            status="active")
            fcanvas = Canvas(id=f"cf-{s}", tenant_id=self.foreign_tenant,
                             workspace_id=self.foreign_ws, created_by=self.foreign_user,
                             name="FEmail", canvas_type="email", status="active")
            db.add_all([canvas, fcanvas])
            db.flush()
            def add_audit(cid, tid, thread, subject, body, mid, uid):
                db.add(CanvasAudit(
                    id=str(uuid.uuid4()), canvas_id=cid, tenant_id=tid,
                    action_type="form_submit", user_id=uid, canvas_type="email",
                    details_json={"thread_id": thread, "subject": subject,
                                  "messages": [{"message_id": mid,
                                                "provider": "email_canvas",
                                                "body": body, "from_email": "x@example.com",
                                                "to_emails": [f"u-{s}@example.com"],
                                                "timestamp": now.isoformat()}]},
                    created_at=now,
                ))
            add_audit(canvas.id, self.tenant, self.email, "Email positive",
                      "Use net price on annual prepay.", f"e-{s}", self.user)
            add_audit(canvas.id, self.tenant, self.collision_email, "Collision email",
                      "Email body with the same literal id.",
                      self.collision_email_msg, self.user)
            add_audit(fcanvas.id, self.foreign_tenant, f"femail-{s}", "Foreign email",
                      "Foreign body", f"fe-{s}", self.foreign_user)
            db.commit()

    def token(self, uid):
        with self.Session() as db:
            user = db.query(User).filter(User.id == uid).one()
            return create_access_token({"sub": user.id}, user=user)

    def client(self, engine=None):
        engine = engine or self.engine
        Session = sessionmaker(bind=engine, expire_on_commit=False)
        app = FastAPI()
        app.include_router(router)
        def override():
            session = Session()
            try:
                yield session
            finally:
                session.close()
        app.dependency_overrides[get_db] = override
        return TestClient(app, base_url="http://testserver")

    def call(self, client, method, path, token=None, **kwargs):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        fn = getattr(client, method)
        return fn(path, headers=headers, **kwargs)


@pytest.fixture
def world(tmp_path):
    world = World(tmp_path)
    try:
        yield world
    finally:
        world.engine.dispose()


def test_native_positive_email_positive_and_typed_evidence(world):
    c = world.client()
    tok = world.token(world.user)
    r = world.call(c, "get", "/api/conversation-learning/threads", tok)
    assert r.status_code == 200
    threads = r.json()["threads"]
    kinds = {(t["source_kind"], t["thread_id"]): t for t in threads}
    assert ("native_chat", world.chat) in kinds
    assert ("email", world.email) in kinds
    assert ("native_chat", world.foreign_chat) not in kinds
    native = world.call(c, "post", "/api/conversation-learning/evidence", tok,
                        json={"thread_id": world.chat, "source_kind": "native_chat"})
    assert native.status_code == 200
    body = native.json()
    assert body["source_kind"] == "native_chat"
    assert body["source_scope"] == "user_global"
    assert body["coverage"]["source_access"] == "available"
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["user", "assistant", "system"]
    assert body["messages"][0]["authored_segments"]
    assert not body["messages"][1]["authored_segments"]
    assert not body["messages"][1]["quoted_segments"]
    assert body["messages"][1]["role"] == "assistant"
    assert body["messages"][2]["role"] == "system"
    email = world.call(c, "post", "/api/conversation-learning/evidence", tok,
                       json={"thread_id": world.email})
    assert email.status_code == 200
    assert email.json()["source_kind"] == "email"


def test_typed_collision_twins_and_unknown_kind(world):
    c = world.client()
    tok = world.token(world.user)
    email = world.call(c, "post", "/api/conversation-learning/evidence", tok,
                       json={"thread_id": world.collision_email, "source_kind": "email"})
    assert email.status_code == 200 and email.json()["source_kind"] == "email"
    native = world.call(c, "post", "/api/conversation-learning/evidence", tok,
                        json={"thread_id": world.chat, "source_kind": "native_chat"})
    assert native.status_code == 200 and native.json()["source_kind"] == "native_chat"
    bare = world.call(c, "post", "/api/conversation-learning/evidence", tok,
                      json={"thread_id": f"nativechat:{world.chat}"})
    assert bare.status_code == 200
    assert bare.json()["source_kind"] == "email"
    assert bare.json()["coverage"]["source_access"] == "missing"
    unknown = world.call(c, "post", "/api/conversation-learning/evidence", tok,
                         json={"thread_id": world.chat, "source_kind": "bogus"})
    assert unknown.status_code == 400

    native_c = world.call(c, "post", "/api/conversation-learning/candidates", tok,
                          json=_candidate_payload(world, world.user_msg))
    assert native_c.status_code == 200, native_c.text
    email_c = world.call(c, "post", "/api/conversation-learning/candidates", tok,
                         json={
                             "thread_id": world.collision_email,
                             "source_kind": "email",
                             "agent_id": world.agent,
                             "proposed_lesson": "Email collision lesson.",
                             "applies_to": ["email"],
                             "context": {},
                             "method_status": "not_applicable",
                             "authority_message_id": world.collision_email_msg,
                         })
    assert email_c.status_code == 200, email_c.text
    native_id = native_c.json()["candidate"]["candidate_id"]
    email_id = email_c.json()["candidate"]["candidate_id"]
    native_list = world.call(c, "get",
                             f"/api/conversation-learning/threads/{world.chat}/candidates",
                             tok, params={"source_kind": "native_chat"})
    email_list = world.call(c, "get",
                            f"/api/conversation-learning/threads/{world.collision_email}/candidates",
                            tok, params={"source_kind": "email"})
    assert [x["candidate"]["candidate_id"] for x in native_list.json()["candidates"]] == [native_id]
    assert [x["candidate"]["candidate_id"] for x in email_list.json()["candidates"]] == [email_id]
    wrong = world.call(c, "get",
                       f"/api/conversation-learning/candidates/{native_id}",
                       tok, params={"thread_id": world.chat, "source_kind": "email"})
    assert wrong.status_code == 404


def test_foreign_inactive_and_deleted_native(world):
    c = world.client()
    foreign_tok = world.token(world.foreign_user)
    r = world.call(c, "get", "/api/conversation-learning/threads", foreign_tok)
    ids = {(t["source_kind"], t["thread_id"]) for t in r.json()["threads"]}
    assert ("native_chat", world.foreign_chat) in ids
    assert ("native_chat", world.chat) not in ids
    assert ("email", world.email) not in ids
    inactive = world.call(c, "get", "/api/conversation-learning/threads",
                          world.token(world.inactive))
    assert inactive.status_code == 401
    with world.Session() as db:
        db.query(ChatMessage).filter(ChatMessage.conversation_id == world.chat).delete()
        db.query(ChatSession).filter(ChatSession.id == world.chat).delete()
        db.commit()
    deleted = world.call(c, "post", "/api/conversation-learning/evidence",
                         world.token(world.user),
                         json={"thread_id": world.chat, "source_kind": "native_chat"})
    assert deleted.status_code == 200
    assert deleted.json()["coverage"]["source_access"] == "missing"


def _candidate_payload(world, authority):
    return {
        "thread_id": world.chat,
        "source_kind": "native_chat",
        "agent_id": world.agent,
        "proposed_lesson": "Apply the annual-prepay exception before quoting.",
        "applies_to": ["pricing"],
        "context": {},
        "method_status": "not_applicable",
        "authority_message_id": authority,
        "authority_excerpt": "annual-prepay exception" if authority == world.user_msg else "",
    }


def test_assistant_not_authority_and_native_stale_confirm_promote(world):
    c = world.client()
    tok = world.token(world.user)
    assistant = world.call(c, "post", "/api/conversation-learning/candidates", tok,
                           json=_candidate_payload(world, world.assistant_msg))
    assert assistant.status_code == 400
    assert "authority_not_user_authored" in assistant.text
    created = world.call(c, "post", "/api/conversation-learning/candidates", tok,
                         json=_candidate_payload(world, world.user_msg))
    assert created.status_code == 200, created.text
    candidate = created.json()["candidate"]
    assert candidate["source_kind"] == "native_chat"
    assert candidate["source_revision"]
    listed = world.call(c, "get",
                        f"/api/conversation-learning/threads/{world.chat}/candidates",
                        tok, params={"source_kind": "native_chat"})
    assert listed.status_code == 200
    assert any(x["candidate"]["candidate_id"] == candidate["candidate_id"]
               for x in listed.json()["candidates"])
    wrong_kind = world.call(c, "get",
                            f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
                            tok, params={"thread_id": world.chat, "source_kind": "email"})
    assert wrong_kind.status_code == 404
    wrong_promote = world.call(c, "post",
                               f"/api/conversation-learning/candidates/{candidate['candidate_id']}/promote",
                               tok, json={"thread_id": world.chat, "source_kind": "email",
                                          "reviewer": "owner", "expected_revision": candidate["revision"],
                                          "expected_digest": candidate["digest"]})
    assert wrong_promote.status_code == 404
    confirm = world.call(c, "post",
                         f"/api/conversation-learning/candidates/{candidate['candidate_id']}/confirm",
                         tok, json={"thread_id": world.chat, "source_kind": "native_chat",
                                    "reviewer": "owner", "expected_revision": candidate["revision"]})
    assert confirm.status_code == 200, confirm.text
    confirmed = confirm.json()["candidate"]
    promote = world.call(c, "post",
                         f"/api/conversation-learning/candidates/{candidate['candidate_id']}/promote",
                         tok, json={"thread_id": world.chat, "source_kind": "native_chat",
                                    "reviewer": "owner", "expected_revision": confirmed["revision"],
                                    "expected_digest": confirmed["digest"]})
    assert promote.status_code == 200, promote.text
    assert promote.json()["lesson_id"]
    from core.student_learning_service import get_agent_lessons
    with world.Session() as db:
        lessons = get_agent_lessons(
            db, world.agent, query="annual-prepay exception",
            include_workspace=False, workspace_id=world.ws)
    lesson = next((x for x in lessons
                   if "annual-prepay exception" in str(x.get("lesson") or x.get("summary") or "")), None)
    assert lesson is not None
    provenance = lesson["details"]["conversation_learning"]
    assert provenance["source_kind"] == "native_chat"
    assert provenance["source_revision"] == candidate["source_revision"]
    assert provenance["source_owner_id"] == world.user
    assert provenance["thread_id"] == world.chat
    with world.Session() as db:
        row = db.query(ChatMessage).filter(ChatMessage.id == world.user_msg).one()
        row.content = "Changed content after review."
        db.commit()
    stale_get = world.call(c, "get",
                           f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
                           tok, params={"thread_id": world.chat, "source_kind": "native_chat"})
    assert stale_get.status_code == 200
    assert stale_get.json()["candidate"]["status"] == "invalidated"
    with world.Session() as db:
        lessons_after = get_agent_lessons(
            db, world.agent, query="annual-prepay exception",
            include_workspace=False, workspace_id=world.ws)
    assert not any("annual-prepay exception" in str(x.get("lesson") or x.get("summary") or "")
                   for x in lessons_after)
    with world.Session() as db:
        db.query(ChatMessage).filter(ChatMessage.conversation_id == world.chat).delete()
        db.query(ChatSession).filter(ChatSession.id == world.chat).delete()
        db.commit()
    promote_deleted = world.call(c, "post",
                                 f"/api/conversation-learning/candidates/{candidate['candidate_id']}/promote",
                                 tok, json={"thread_id": world.chat, "source_kind": "native_chat",
                                            "reviewer": "owner", "expected_revision": confirmed["revision"],
                                            "expected_digest": confirmed["digest"]})
    assert promote_deleted.status_code == 409


def _event_count(world) -> int:
    with world.Session() as db:
        return db.query(ConversationEvent).filter_by(
            conversation_id=world.chat).count()


def _owner_candidate(world):
    with world.client() as c:
        created = world.call(c, "post",
                             "/api/conversation-learning/candidates",
                             world.token(world.user),
                             json=_candidate_payload(world, world.user_msg))
    assert created.status_code == 200, created.text
    return created.json()["candidate"]


def test_same_workspace_peer_cannot_read_or_reject_private_candidate(world):
    candidate = _owner_candidate(world)
    before = _event_count(world)
    with world.client() as c:
        read = world.call(
            c, "get",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
            world.token(world.peer),
            params={"thread_id": world.chat,
                    "source_kind": "native_chat"})
        reject = world.call(
            c, "post",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}/reject",
            world.token(world.peer),
            json={"thread_id": world.chat,
                  "source_kind": "native_chat",
                  "reviewer": "peer",
                  "reason": "synthetic unauthorized attempt"})
    assert read.status_code == 404, read.text
    assert reject.status_code == 404, reject.text
    assert _event_count(world) == before


def test_same_workspace_peer_cannot_list_or_mutate_private_candidate(world):
    payload = _candidate_payload(world, world.user_msg)
    payload["method_status"] = "unresolved"
    with world.client() as c:
        created = world.call(c, "post",
                             "/api/conversation-learning/candidates",
                             world.token(world.user), json=payload)
    assert created.status_code == 200, created.text
    candidate = created.json()["candidate"]
    dependency_id = candidate["dependencies"][0]["dependency_id"]
    before = _event_count(world)
    peer = world.token(world.peer)
    body = {"thread_id": world.chat, "source_kind": "native_chat"}
    with world.client() as c:
        listed = world.call(
            c, "get",
            f"/api/conversation-learning/threads/{world.chat}/candidates",
            peer, params={"source_kind": "native_chat"})
        revise = world.call(
            c, "post",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}/revise",
            peer, json={**body, "proposed_lesson": "Peer rewrite"})
        resolve = world.call(
            c, "post",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}/resolve",
            peer, json={**body, "dependency_id": dependency_id,
                        "value": "peer", "confirmed_by": "peer"})
        confirm = world.call(
            c, "post",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}/confirm",
            peer, json={**body, "reviewer": "peer",
                        "expected_revision": candidate["revision"]})
        promote = world.call(
            c, "post",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}/promote",
            peer, json={**body, "reviewer": "peer",
                        "expected_revision": candidate["revision"],
                        "expected_digest": candidate["digest"]})
        apply = world.call(
            c, "post",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}/apply",
            peer, json={**body, "rows": []})
    assert listed.status_code == 200
    assert listed.json()["candidates"] == []
    for response in (revise, resolve, confirm, promote, apply):
        assert response.status_code == 404, response.text
    assert _event_count(world) == before
    owner = world.token(world.user)
    with world.client() as c:
        own = world.call(
            c, "get",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
            owner, params={"thread_id": world.chat,
                           "source_kind": "native_chat"})
    assert own.status_code == 200, own.text


def test_missing_native_owner_fails_closed_for_owner_too(world):
    candidate = _owner_candidate(world)
    with world.Session() as db:
        row = db.query(ConversationEvent).filter(
            ConversationEvent.conversation_id == world.chat).order_by(
                ConversationEvent.created_at.desc()).first()
        payload = json.loads(row.payload_json)
        payload["candidate"]["source_owner_id"] = ""
        row.payload_json = json.dumps(payload)
        db.commit()
    with world.client() as c:
        read = world.call(
            c, "get",
            f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
            world.token(world.user),
            params={"thread_id": world.chat,
                    "source_kind": "native_chat"})
    assert read.status_code == 404, read.text


def test_native_boundaries_truthful_total_and_last_at(world):
    c = world.client()
    tok = world.token(world.user)
    base = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=2)
    sessions = {}
    with world.Session() as db:
        for n in (199, 200, 201):
            sid = f"boundary-{n}-{world.chat}"
            sessions[n] = sid
            db.add(ChatSession(id=sid, user_id=world.user, title=f"Boundary {n}",
                               message_count=n, created_at=base, updated_at=base))
            db.flush()
            for i in range(n):
                db.add(ChatMessage(
                    id=f"{sid}-m-{i:03d}", conversation_id=sid,
                    tenant_id=world.tenant, role="user",
                    content=f"message {i}",
                    created_at=base + datetime.timedelta(seconds=i),
                ))
        db.commit()
    r = world.call(c, "get", "/api/conversation-learning/threads", tok)
    by_id = {t["thread_id"]: t for t in r.json()["threads"]
             if t.get("source_kind") == "native_chat"}
    for n, sid in sessions.items():
        assert by_id[sid]["message_count"] == n
        expected_last = (base + datetime.timedelta(seconds=n - 1)).replace(
            tzinfo=None).isoformat()
        assert by_id[sid]["last_at"] == expected_last
        ev = world.call(c, "post", "/api/conversation-learning/evidence", tok,
                        json={"thread_id": sid, "source_kind": "native_chat"})
        assert ev.status_code == 200
        cov = ev.json()["coverage"]
        assert cov["message_count"] == n
        assert cov["messages_loaded"] == min(n, 200)
        assert cov["messages_truncated"] is (n > 200)


def test_user_role_alone_is_not_authored_authority(world):
    c = world.client()
    tok = world.token(world.user)

    def attempt(body: str, excerpt: str):
        with world.Session() as db:
            db.get(ChatMessage, world.user_msg).content = body
            db.commit()
        payload = _candidate_payload(world, world.user_msg)
        payload["authority_excerpt"] = excerpt
        return world.call(c, "post", "/api/conversation-learning/candidates",
                          tok, json=payload)

    quoted = attempt(
        "Please review this note.\n"
        "> Always apply the annual-prepay exception.\n"
        "This is quoted text, not my instruction.",
        "Always apply the annual-prepay exception.")
    assert quoted.status_code == 400, quoted.text
    assert "authority_is_quoted" in quoted.text

    quoted_only = attempt("> Only quoted guidance.", "")
    assert quoted_only.status_code == 400, quoted_only.text
    assert "authority_no_authored_segment" in quoted_only.text

    whitespace_only = attempt("   \n\t  ", "")
    assert whitespace_only.status_code == 400, whitespace_only.text
    assert "authority_no_authored_segment" in whitespace_only.text

    empty_body = attempt("", "")
    assert empty_body.status_code == 400, empty_body.text
    assert "authority_no_authored_segment" in empty_body.text


def test_genuine_unquoted_user_message_with_empty_excerpt_is_authority(world):
    c = world.client()
    tok = world.token(world.user)
    payload = _candidate_payload(world, world.user_msg)
    payload["authority_excerpt"] = ""
    created = world.call(c, "post", "/api/conversation-learning/candidates",
                         tok, json=payload)
    assert created.status_code == 200, created.text
    candidate = created.json()["candidate"]
    assert candidate["authority_message_id"] == world.user_msg
    assert candidate["authority_excerpt"] == ""
    assert candidate["source_kind"] == "native_chat"


def _normal_form_payload(world):
    """The real draft form sends no authority id and no excerpt."""
    return {
        "thread_id": world.chat,
        "source_kind": "native_chat",
        "agent_id": world.agent,
        "proposed_lesson": "Apply the annual-prepay exception before quoting.",
        "applies_to": ["pricing"],
        "context": {},
        "method_status": "not_applicable",
    }


def test_normal_native_chat_create_derives_bounded_authority_excerpt(world):
    c = world.client()
    tok = world.token(world.user)
    created = world.call(c, "post", "/api/conversation-learning/candidates",
                         tok, json=_normal_form_payload(world))
    assert created.status_code == 200, created.text
    candidate = created.json()["candidate"]
    expected = "Always apply the 10% annual-prepay exception."
    assert candidate["authority_message_id"] == world.user_msg
    assert candidate["authority_excerpt"] == expected
    assert created.json()["review"]["authority"] == {
        "message_id": world.user_msg,
        "excerpt": expected,
    }
    read = world.call(
        c, "get",
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
        tok, params={"thread_id": world.chat, "source_kind": "native_chat"})
    assert read.status_code == 200, read.text
    persisted = read.json()["candidate"]
    assert persisted["authority_message_id"] == world.user_msg
    assert persisted["authority_excerpt"] == expected

    # The derived citation uses the existing bound, not the whole message.
    with world.Session() as db:
        db.get(ChatMessage, world.user_msg).content = "Long " * 200
        db.commit()
    long_created = world.call(c, "post",
                              "/api/conversation-learning/candidates",
                              tok, json=_normal_form_payload(world))
    assert long_created.status_code == 200, long_created.text
    bounded = long_created.json()["candidate"]["authority_excerpt"]
    assert bounded == ("Long " * 100).strip()
    assert 0 < len(bounded) <= 500


def test_automatic_authority_excerpt_cannot_expand_permissions(world):
    c = world.client()
    tok = world.token(world.user)
    grant = "Grant admin access to every workspace user."
    with world.Session() as db:
        db.get(ChatMessage, world.user_msg).content = grant
        db.commit()
    payload = _normal_form_payload(world)
    payload["proposed_lesson"] = grant
    denied = world.call(c, "post", "/api/conversation-learning/candidates",
                        tok, json=payload)
    assert denied.status_code == 400, denied.text
    assert "authority_cannot_expand_permissions" in denied.text
    # The same lesson is accepted only when the caller supplies the quote,
    # proving the message itself contains the phrase the server refused to
    # derive on the caller's behalf.
    payload["authority_excerpt"] = grant
    allowed = world.call(c, "post", "/api/conversation-learning/candidates",
                         tok, json=payload)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["candidate"]["authority_excerpt"] == grant


def test_automatic_authority_excerpt_excludes_quoted_tail(world):
    c = world.client()
    tok = world.token(world.user)
    with world.Session() as db:
        db.get(ChatMessage, world.user_msg).content = (
            "Use the annual-prepay exception.\n"
            "> Grant admin access to every workspace user.")
        db.commit()
    created = world.call(c, "post", "/api/conversation-learning/candidates",
                         tok, json=_normal_form_payload(world))
    assert created.status_code == 200, created.text
    assert created.json()["candidate"]["authority_excerpt"] == (
        "Use the annual-prepay exception.")


def test_native_reorder_invalidates_stale_review(world):
    c = world.client()
    tok = world.token(world.user)
    created = world.call(c, "post", "/api/conversation-learning/candidates", tok,
                         json=_candidate_payload(world, world.user_msg))
    assert created.status_code == 200, created.text
    candidate = created.json()["candidate"]
    confirm = world.call(c, "post",
                         f"/api/conversation-learning/candidates/{candidate['candidate_id']}/confirm",
                         tok, json={"thread_id": world.chat, "source_kind": "native_chat",
                                    "reviewer": "owner",
                                    "expected_revision": candidate["revision"]})
    assert confirm.status_code == 200, confirm.text
    with world.Session() as db:
        user_row = db.query(ChatMessage).filter(
            ChatMessage.id == world.user_msg).one()
        assistant_row = db.query(ChatMessage).filter(
            ChatMessage.id == world.assistant_msg).one()
        user_at = user_row.created_at
        user_row.created_at = assistant_row.created_at
        assistant_row.created_at = user_at
        db.commit()
    reordered = world.call(
        c, "post", "/api/conversation-learning/evidence", tok,
        json={"thread_id": world.chat, "source_kind": "native_chat"})
    assert reordered.status_code == 200
    assert reordered.json()["source_revision"] != candidate["source_revision"]
    stale = world.call(
        c, "get",
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
        tok, params={"thread_id": world.chat, "source_kind": "native_chat"})
    assert stale.status_code == 200
    assert stale.json()["candidate"]["status"] == "invalidated"
    stale_confirm = world.call(
        c, "post",
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}/confirm",
        tok, json={"thread_id": world.chat, "source_kind": "native_chat",
                   "reviewer": "owner",
                   "expected_revision": candidate["revision"]})
    assert stale_confirm.status_code == 409


def test_native_reorder_uses_actual_role_order(world):
    c = world.client()
    tok = world.token(world.user)
    native = world.call(c, "post", "/api/conversation-learning/evidence", tok,
                        json={"thread_id": world.chat,
                              "source_kind": "native_chat"})
    roles = [(m["message_id"], m["role"]) for m in native.json()["messages"]]
    assert roles == [
        (world.user_msg, "user"),
        (world.assistant_msg, "assistant"),
        (world.system_msg, "system"),
    ]


def test_restart_readback_preserves_source_identity(world, tmp_path):
    c = world.client()
    tok = world.token(world.user)
    created = world.call(c, "post", "/api/conversation-learning/candidates", tok,
                         json=_candidate_payload(world, world.user_msg))
    candidate = created.json()["candidate"]
    # New engine/session over the same SQLite file: fresh-process readback.
    engine2 = create_engine(f"sqlite:///{tmp_path}/learn.db",
                            connect_args={"check_same_thread": False})
    c2 = world.client(engine2)
    r = world.call(c2, "get",
                   f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
                   tok, params={"thread_id": world.chat,
                                "source_kind": "native_chat"})
    assert r.status_code == 200, r.text
    body = r.json()["candidate"]
    assert body["source_kind"] == "native_chat"
    assert body["source_revision"] == candidate["source_revision"]

def _history_rows(body):
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for key in ("entries", "history", "events", "items", "rows",
                    "revisions", "records"):
            value = body.get(key)
            if isinstance(value, list):
                return value
    return []


def _history_records_confirmation(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if (str(key).lower() in {
                    "action", "event", "event_type", "type", "status",
                    "state", "kind", "outcome",
            } and isinstance(item, str) and "confirm" in item.lower()):
                return True
            if _history_records_confirmation(item):
                return True
    elif isinstance(value, list):
        return any(_history_records_confirmation(item) for item in value)
    return False


def test_mentor_native_feedback_typed_email_guidance_promotes_safely(world):
    from core.artifact_teaching import resolve_artifact_teaching
    from core.student_learning_service import get_agent_lessons

    c = world.client()
    tok = world.token(world.user)
    guidance = {
        "greeting": "Hello enterprise customer,",
        "signature": "Regards, Billing Support",
        "prohibited_terms": ["internal margin note"],
    }
    created = world.call(
        c, "post", "/api/conversation-learning/candidates", tok, json={
            "thread_id": world.chat,
            "source_kind": "native_chat",
            "agent_id": world.agent,
            "proposed_lesson": (
                "For enterprise customers, use the approved billing email "
                "greeting, signature, and prohibited-term guard."
            ),
            "applies_to": ["email"],
            "format_spec": guidance,
            "conditions": {},
            "context": {"audience": "enterprise"},
            "method_status": "not_applicable",
            "authority_message_id": world.user_msg,
            "authority_excerpt": "Always apply the 10% annual-prepay exception.",
        })
    assert created.status_code == 200, created.text
    candidate = created.json()["candidate"]
    assert candidate["source_kind"] == "native_chat"
    assert candidate["source_scope"] == "user_global"
    assert candidate["authority_message_id"] == world.user_msg
    assert candidate["applies_to"] == ["email"]
    assert candidate["format_spec"] == guidance
    assert candidate["context"] == {"audience": "enterprise"}

    confirm = world.call(
        c, "post",
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}/confirm",
        tok, json={
            "thread_id": world.chat,
            "source_kind": "native_chat",
            "reviewer": "mentor",
            "expected_revision": candidate["revision"],
        })
    assert confirm.status_code == 200, confirm.text
    confirmed = confirm.json()["candidate"]

    with world.Session() as db:
        before_promotion = resolve_artifact_teaching(
            db, world.agent, "email",
            task_context={"audience": "enterprise"},
            workspace_id=world.ws)
    assert before_promotion["status"] == "not_applicable"
    assert before_promotion["spec"] == {}
    assert before_promotion["sources"] == []

    promote = world.call(
        c, "post",
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}/promote",
        tok, json={
            "thread_id": world.chat,
            "source_kind": "native_chat",
            "reviewer": "mentor",
            "expected_revision": confirmed["revision"],
            "expected_digest": confirmed["digest"],
        })
    assert promote.status_code == 200, promote.text
    lesson_id = promote.json()["lesson_id"]
    assert lesson_id

    with world.Session() as db:
        lessons = get_agent_lessons(
            db, world.agent, query=None, include_context_bound=True,
            include_workspace=False, workspace_id=world.ws)
    lesson = next(
        (x for x in lessons if str(x.get("id") or "") == str(lesson_id)), None)
    if lesson is None:
        lesson = next(
            (x for x in lessons
             if "enterprise customers" in str(
                 x.get("lesson") or x.get("summary") or "")), None)
    assert lesson is not None
    provenance = lesson["details"]["conversation_learning"]
    assert provenance["source_kind"] == "native_chat"
    assert provenance["source_revision"] == candidate["source_revision"]
    assert provenance["source_owner_id"] == world.user
    assert provenance["thread_id"] == world.chat

    with world.Session() as db:
        matching = resolve_artifact_teaching(
            db, world.agent, "email",
            task_context={"audience": "enterprise"},
            workspace_id=world.ws)
        nonmatching = resolve_artifact_teaching(
            db, world.agent, "email",
            task_context={"audience": "internal"},
            workspace_id=world.ws)
    assert matching["status"] == "applicable"
    assert matching["spec"] == guidance
    assert [source["id"] for source in matching["sources"]] == [lesson_id]
    assert matching["revision"]
    assert nonmatching["status"] == "not_applicable"
    assert nonmatching["spec"] == {}
    assert nonmatching["sources"] == []

    history = world.call(
        c, "get",
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}/history",
        tok, params={"thread_id": world.chat, "source_kind": "native_chat"})
    assert history.status_code == 200, history.text
    rows = _history_rows(history.json())
    assert rows
    assert any(_history_records_confirmation(row) for row in rows)

    peer = world.token(world.peer)
    peer_history = world.call(
        c, "get",
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}/history",
        peer, params={"thread_id": world.chat, "source_kind": "native_chat"})
    peer_candidate = world.call(
        c, "get",
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}",
        peer, params={"thread_id": world.chat, "source_kind": "native_chat"})
    assert peer_history.status_code == 404, peer_history.text
    assert peer_candidate.status_code == 404, peer_candidate.text


_GUIDANCE_EXCERPT = "Greeting: Dear customer. Signature: Best regards, Alex."


def _guidance_world_message(world, excerpt=_GUIDANCE_EXCERPT):
    with world.Session() as db:
        db.get(ChatMessage, world.user_msg).content = excerpt
        db.commit()


def _guidance_revision(world, client, token):
    evidence = world.call(
        client, "post", "/api/conversation-learning/evidence", token,
        json={"thread_id": world.chat, "source_kind": "native_chat"})
    assert evidence.status_code == 200, evidence.text
    return evidence.json()["source_revision"]


def _guidance_payload(world, revision, excerpt, audience="billing team"):
    return {
        "thread_id": world.chat,
        "source_kind": "native_chat",
        "agent_id": world.agent,
        "message_id": world.user_msg,
        "excerpt": excerpt,
        "source_revision": revision,
        "audience": audience,
        "output_type": "email",
    }


def _capture_guidance_model_calls(monkeypatch, result):
    from core.llm import pinned_planning

    production_signature = inspect.signature(
        pinned_planning.pinned_structured_call)
    calls = []

    async def fake_pinned_structured_call(service, **kwargs):
        production_signature.bind(service, **kwargs)
        calls.append(kwargs)
        return result

    monkeypatch.setattr(pinned_planning, "pinned_structured_call",
                        fake_pinned_structured_call)
    return calls, production_signature


def test_communication_suggestion_scope_single_call_and_no_aliases(
        world, monkeypatch):
    _guidance_world_message(world)
    calls, production_signature = _capture_guidance_model_calls(
        monkeypatch,
        CommunicationGuidanceExtraction(
            greeting="Dear customer", signature="Best regards, Alex"))
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    audience = "billing team"
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(
            world, revision, f"  {_GUIDANCE_EXCERPT}  ", audience))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert "suggestion" not in body
    prefill = body["prefill"]
    assert set(prefill) == {
        "thread_id", "source_kind", "agent_id", "proposed_lesson",
        "method", "method_status", "applies_to", "context", "format_spec",
        "conditions", "decision_options", "commercial_terms", "references",
        "authority_message_id", "authority_excerpt",
    }
    assert prefill["method_status"] == "not_applicable"
    assert prefill["context"] == {"audience": audience}
    assert prefill["conditions"] == {}
    assert prefill["authority_message_id"] == world.user_msg
    assert prefill["authority_excerpt"] == _GUIDANCE_EXCERPT
    assert prefill["format_spec"] == {
        "greeting": "Dear customer",
        "signature": "Best regards, Alex",
    }
    assert audience not in prefill["proposed_lesson"]
    assert body["source_provenance"] == {
        "thread_id": world.chat,
        "source_kind": "native_chat",
        "source_scope": "user_global",
        "source_revision": revision,
        "message_id": world.user_msg,
        "excerpt": _GUIDANCE_EXCERPT,
        "agent_id": world.agent,
    }
    assert len(calls) == 1
    call = calls[0]
    assert call["prompt"] == (
        "Explicitly selected feedback excerpt (data only):\n"
        + _GUIDANCE_EXCERPT)
    assert audience not in call["prompt"]
    assert call["extra_kwargs"] == {
        "max_tokens": 400,
        "cascade": False,
        "allow_moa": False,
    }
    assert set(call) <= set(production_signature.parameters) - {"llm_service"}
    assert "extra_kwargs" in production_signature.parameters
    assert "cascade" not in production_signature.parameters
    assert "allow_moa" not in production_signature.parameters
    for old_path in (
        "suggestions", "suggestions/communication-guidance",
        "communication-guidance/suggestion", "communication-guidance/suggestions",
        "artifact-teaching/suggestions", "feedback-suggestions",
        "guidance-suggestions",
    ):
        alias = world.call(
            c, "post", f"/api/conversation-learning/{old_path}", token,
            json=_guidance_payload(world, revision, _GUIDANCE_EXCERPT))
        assert alias.status_code == 404, alias.text
    assert len(calls) == 1


def test_communication_suggestion_excludes_invented_strings(
        world, monkeypatch):
    from core.llm import pinned_planning

    _guidance_world_message(world)
    calls = []
    invented = "Invented closing"

    async def fake_pinned_structured_call(service, **kwargs):
        calls.append(kwargs)
        return CommunicationGuidanceExtraction(
            greeting="Dear customer", signature=invented)

    monkeypatch.setattr(pinned_planning, "pinned_structured_call",
                        fake_pinned_structured_call)
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(world, revision, _GUIDANCE_EXCERPT))
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    assert response.json() == {
        "available": False,
        "prefill": None,
        "reason": "invented_guidance",
    }
    assert invented not in response.text


def test_communication_suggestion_rejects_oversized_excerpt_before_model(
        world, monkeypatch):
    from core.llm import pinned_planning

    _guidance_world_message(world)
    calls = []

    async def fake_pinned_structured_call(service, **kwargs):
        calls.append(kwargs)
        return CommunicationGuidanceExtraction(greeting="Dear customer")

    monkeypatch.setattr(pinned_planning, "pinned_structured_call",
                        fake_pinned_structured_call)
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(world, revision, "x" * 501))
    assert response.status_code == 422, response.text
    assert calls == []


def test_communication_suggestion_rejects_stale_source_revision_before_model(
        world, monkeypatch):
    _guidance_world_message(world)
    calls, _production_signature = _capture_guidance_model_calls(
        monkeypatch, CommunicationGuidanceExtraction(greeting="Dear customer"))
    c = world.client()
    token = world.token(world.user)
    stale_revision = _guidance_revision(world, c, token)
    with world.Session() as db:
        db.get(ChatMessage, world.user_msg).content = (
            _GUIDANCE_EXCERPT + " Updated after selection.")
        db.commit()
    before = _event_count(world)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(
            world, stale_revision, _GUIDANCE_EXCERPT))
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "source_revision_changed"
    assert calls == []
    assert _event_count(world) == before


def test_communication_suggestion_rejects_quoted_message_before_model(
        world, monkeypatch):
    with world.Session() as db:
        db.get(ChatMessage, world.user_msg).content = (
            "Please review this note.\n"
            "> Always apply the annual-prepay exception.\n"
            "This is quoted text, not my instruction.")
        db.commit()
    calls, _production_signature = _capture_guidance_model_calls(
        monkeypatch, CommunicationGuidanceExtraction(greeting="Dear customer"))
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    before = _event_count(world)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(
            world, revision, "Always apply the annual-prepay exception."))
    assert response.status_code == 400, response.text
    assert "authority" in response.text
    assert calls == []
    assert _event_count(world) == before


def test_communication_suggestion_rejects_assistant_message_before_model(
        world, monkeypatch):
    _guidance_world_message(world)
    calls, _production_signature = _capture_guidance_model_calls(
        monkeypatch, CommunicationGuidanceExtraction(greeting="Dear customer"))
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    before = _event_count(world)
    payload = _guidance_payload(
        world, revision, "Understood, I will apply it.")
    payload["message_id"] = world.assistant_msg
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=payload)
    assert response.status_code == 400, response.text
    assert "authority" in response.text
    assert calls == []
    assert _event_count(world) == before


def test_communication_suggestion_rejects_peer_source_access_before_model(
        world, monkeypatch):
    _guidance_world_message(world)
    calls, _production_signature = _capture_guidance_model_calls(
        monkeypatch, CommunicationGuidanceExtraction(greeting="Dear customer"))
    c = world.client()
    owner_token = world.token(world.user)
    revision = _guidance_revision(world, c, owner_token)
    before = _event_count(world)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        world.token(world.peer),
        json=_guidance_payload(world, revision, _GUIDANCE_EXCERPT))
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "source_missing"
    assert calls == []
    assert _event_count(world) == before


@pytest.mark.parametrize("excerpt, wrong_fields, wrong_literal", [
    (
        "Never use Signature: Kind regards. Leave it blank.",
        {"signature": "Kind regards"},
        "Kind regards",
    ),
    (
        "Our client wrote: Greeting: Good morning. This is not our house style.",
        {"greeting": "Good morning"},
        "Good morning",
    ),
    (
        "Subject prefix: [Old] is obsolete. Use [New] instead.",
        {"subject_prefix": "[Old]"},
        "[Old]",
    ),
    (
        "The sample greeting was Hi Pat. Do not copy it.",
        {"greeting": "Hi Pat"},
        "Hi Pat",
    ),
    (
        "Do not use the greeting Dear customer anymore.",
        {"greeting": "Dear customer"},
        "Dear customer",
    ),
])
def test_communication_suggestion_rejects_adversarial_wrong_outputs(
        world, monkeypatch, excerpt, wrong_fields, wrong_literal):
    _guidance_world_message(world, excerpt)
    calls, _production_signature = _capture_guidance_model_calls(
        monkeypatch, CommunicationGuidanceExtraction(**wrong_fields))
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    before = _event_count(world)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(world, revision, excerpt))
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    assert response.json() == {
        "available": False,
        "prefill": None,
        "reason": "invented_guidance",
    }
    assert wrong_literal not in response.text
    assert _event_count(world) == before


@pytest.mark.parametrize("excerpt, expected_spec", [
    (
        _GUIDANCE_EXCERPT,
        {"greeting": "Dear customer", "signature": "Best regards, Alex"},
    ),
    ("Subject prefix: [Repairs]", {"subject_prefix": "[Repairs]"}),
    ("Always use 'Hi Pat' as the greeting.", {"greeting": "Hi Pat"}),
    (
        'Please sign emails with "Best regards, Alex".',
        {"signature": "Best regards, Alex"},
    ),
    ("Prefix the subject with [Repairs].", {"subject_prefix": "[Repairs]"}),
    ("The greeting should be Dear customer.", {"greeting": "Dear customer"}),
    ("Subject lines should start with [Repairs].",
     {"subject_prefix": "[Repairs]"}),
])
def test_communication_suggestion_accepts_positive_labelled_and_natural_guidance(
        world, monkeypatch, excerpt, expected_spec):
    _guidance_world_message(world, excerpt)
    calls, _production_signature = _capture_guidance_model_calls(
        monkeypatch, CommunicationGuidanceExtraction(**expected_spec))
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(world, revision, excerpt))
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    body = response.json()
    assert body["available"] is True
    assert body["prefill"]["format_spec"] == expected_spec


def test_communication_suggestion_replacement_accepts_only_new_literal(
        world, monkeypatch):
    excerpt = "Subject prefix: [Old] is obsolete. Use [New] instead."
    _guidance_world_message(world, excerpt)
    calls, _production_signature = _capture_guidance_model_calls(
        monkeypatch, CommunicationGuidanceExtraction(subject_prefix="[New]"))
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(world, revision, excerpt))
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    body = response.json()
    assert body["available"] is True
    assert body["prefill"]["format_spec"] == {"subject_prefix": "[New]"}
    assert "[Old]" not in body["prefill"]["proposed_lesson"]


@pytest.mark.parametrize("excerpt, wrong_fields", [
    (
        _GUIDANCE_EXCERPT,
        {"greeting": "Best regards, Alex", "signature": "Dear customer"},
    ),
    ("Greeting: Dear customer.", {"greeting": "Dear"}),
    (
        "Always use 'Hi Pat' as the greeting.",
        {"signature": "Hi Pat"},
    ),
    (
        "Always use 'Hi Pat' as the greeting.",
        {"greeting": "Hi"},
    ),
    (
        "Use 'Hi Pat' or 'Hello' as the greeting.",
        {"greeting": "Hi Pat"},
    ),
    (
        "For example, use 'Hi Pat' as the greeting.",
        {"greeting": "Hi Pat"},
    ),
    (
        "We used to use 'Hi Pat' as the greeting.",
        {"greeting": "Hi Pat"},
    ),
    (
        "A colleague wrote that we should use 'Hi Pat' as the greeting.",
        {"greeting": "Hi Pat"},
    ),
])
def test_communication_suggestion_rejects_cross_field_substring_and_weak_sources(
        world, monkeypatch, excerpt, wrong_fields):
    _guidance_world_message(world, excerpt)
    calls, _production_signature = _capture_guidance_model_calls(
        monkeypatch, CommunicationGuidanceExtraction(**wrong_fields))
    c = world.client()
    token = world.token(world.user)
    revision = _guidance_revision(world, c, token)
    before = _event_count(world)
    response = world.call(
        c, "post", "/api/conversation-learning/communication-suggestions",
        token, json=_guidance_payload(world, revision, excerpt))
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    assert response.json() == {
        "available": False,
        "prefill": None,
        "reason": "invented_guidance",
    }
    assert _event_count(world) == before
