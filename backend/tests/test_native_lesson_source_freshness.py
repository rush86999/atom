"""Public native promotion must remain current without opening a review panel."""
import copy
import pytest
from tests.api.test_conversation_learning_native_chat import World, _candidate_payload
from core.models import AgentRegistry, ChatMessage, ChatSession, User
from core.student_learning_service import get_agent_lessons

@pytest.mark.parametrize('reader', ['own', 'sibling'])
@pytest.mark.parametrize('change', ['none', 'message_edit', 'message_delete', 'session_owner', 'owner_inactive'])
def test_native_source_current_at_worktime(tmp_path, reader, change):
    world = World(tmp_path)
    try:
        token = world.token(world.user)
        with world.client() as client:
            r = world.call(client, 'post', '/api/conversation-learning/candidates', token,
                           json=_candidate_payload(world, world.user_msg))
            assert r.status_code == 200
            candidate = r.json()['candidate']
            path = '/api/conversation-learning/candidates/' + candidate['candidate_id']
            body = {'thread_id': world.chat, 'source_kind': 'native_chat',
                    'reviewer': 'ignored-client-label', 'expected_revision': candidate['revision']}
            r = world.call(client, 'post', path + '/confirm', token, json=body)
            assert r.status_code == 200
            confirmed = r.json()['candidate']
            r = world.call(client, 'post', path + '/promote', token,
                           json={**body, 'expected_revision': confirmed['revision'],
                                 'expected_digest': confirmed['digest']})
            assert r.status_code == 200
            lesson_id = r.json()['lesson_id']
        sibling = 'native-source-sibling'
        with world.Session() as db:
            db.add(AgentRegistry(id=sibling, name='Sibling', category='operations',
                                module_path='core.generic_agent', class_name='GenericAgent',
                                user_id=world.user, workspace_id=world.ws, tenant_id=world.tenant,
                                status='supervised', configuration={}, enabled=True))
            db.commit()
        agent_id = world.agent if reader == 'own' else sibling
        with world.Session() as db:
            assert [e['id'] for e in get_agent_lessons(db, agent_id, query='annual prepay exception',
                                                     workspace_id=world.ws)] == [lesson_id]
            journal = copy.deepcopy(db.get(AgentRegistry, world.agent).configuration)
        with world.Session() as db:
            if change == 'message_edit':
                db.get(ChatMessage, world.user_msg).content = 'The previous exception is withdrawn.'
            elif change == 'message_delete':
                db.delete(db.get(ChatMessage, world.user_msg))
            elif change == 'session_owner':
                db.get(ChatSession, world.chat).user_id = world.foreign_user
            elif change == 'owner_inactive':
                db.get(User, world.user).is_active = False
            db.commit()
        # Deliberately no candidate GET: normal work-time retrieval is decisive.
        with world.Session() as db:
            rows = get_agent_lessons(db, agent_id, query='annual prepay exception', workspace_id=world.ws)
            assert [e['id'] for e in rows] == ([lesson_id] if change == 'none' else [])
            assert db.get(AgentRegistry, world.agent).configuration == journal
    finally:
        world.engine.dispose()


def test_revision_check_reads_sql_without_replacing_cached_source(tmp_path):
    from core.conversation_learning import collect_native_chat_thread_evidence, native_chat_source_is_current
    world = World(tmp_path)
    try:
        with world.Session() as db:
            user = db.get(User, world.user)
            revision = collect_native_chat_thread_evidence(db, user, world.chat).source_revision
            cached = db.get(ChatMessage, world.user_msg)
            original = cached.content
            with world.Session() as peer:
                peer.get(ChatMessage, world.user_msg).content = 'Committed peer correction'
                peer.commit()
            assert not native_chat_source_is_current(
                db, owner_id=world.user, thread_id=world.chat, workspace_id=world.ws,
                tenant_id=world.tenant, source_revision=revision)
            assert cached.content == original
    finally:
        world.engine.dispose()


def test_revision_check_does_not_flush_or_commit_caller_edit(tmp_path):
    from core.conversation_learning import collect_native_chat_thread_evidence, native_chat_source_is_current
    world = World(tmp_path)
    try:
        with world.Session() as db:
            user = db.get(User, world.user)
            revision = collect_native_chat_thread_evidence(db, user, world.chat).source_revision
            chat = db.get(ChatSession, world.chat)
            old_title = chat.title
            chat.title = 'Caller chooses when to commit'
            assert native_chat_source_is_current(
                db, owner_id=world.user, thread_id=world.chat, workspace_id=world.ws,
                tenant_id=world.tenant, source_revision=revision)
            assert chat in db.dirty and chat.title == 'Caller chooses when to commit'
            with world.Session() as peer:
                assert peer.get(ChatSession, world.chat).title == old_title
            db.commit()
        with world.Session() as db:
            assert db.get(ChatSession, world.chat).title == 'Caller chooses when to commit'
    finally:
        world.engine.dispose()


def test_unavailable_native_source_withholds_only_bound_entry(monkeypatch):
    import core.conversation_learning as learning
    from core.student_learning_service import _native_source_stale_ids
    def unavailable(*args, **kwargs):
        raise RuntimeError('controlled unavailable source')
    monkeypatch.setattr(learning, 'native_chat_source_is_current', unavailable)
    bound = {'id': 'bound', 'details': {'conversation_learning': {
        'source_kind': 'native_chat', 'source_owner_id': 'owner', 'thread_id': 'thread',
        'workspace_id': 'workspace', 'tenant_id': 'tenant', 'source_revision': 'revision'}}}
    ordinary = {'id': 'ordinary', 'details': {}}
    assert _native_source_stale_ids(object(), [bound, ordinary]) == {'bound'}
