"""Same-slot request cancellation; never local forgetting or task cancellation."""
from copy import deepcopy
import json

import pytest

from core.models import AuditLog, GoalRun, User
from tests.test_assignment_launch_receipt_contract import _counts, _request, _stage_without_dispatch
from tests.test_assignment_launch_retry_probe import _post
from tests.test_assignment_routes import route_env


def test_fresh_launch_scope_comes_from_current_principal(route_env):
    response = route_env['client'].get('/api/assignments/launch-scope')
    assert response.status_code == 200, response.text
    assert response.json() == {'scope': {'actor_id': 'lead-1', 'workspace_id': 'ws-1', 'tenant_id': 'tenant-1'}}
    with route_env['factory']() as peer:
        peer.get(User, 'lead-1').is_active = False
        peer.commit()
    response = route_env['client'].get('/api/assignments/launch-scope')
    assert response.status_code == 403


@pytest.mark.parametrize('field', ['actor_id', 'workspace_id', 'tenant_id'])
def test_original_scope_cannot_move_to_current_account(route_env, tmp_path, field):
    body = _request(tmp_path)
    body['original_scope'] = {'actor_id': 'lead-1', 'workspace_id': 'ws-1', 'tenant_id': 'tenant-1'}
    body['original_scope'][field] = 'different-original'
    response = route_env['client'].post('/api/assignments', json=body)
    assert response.status_code == 403, response.text
    assert _counts(route_env) == (0, 0, 0)


def test_cancellation_seals_same_slot_against_late_original(route_env, tmp_path, monkeypatch):
    import api.assignment_routes as routes
    body = _request(tmp_path)
    async def forbidden(*args, **kwargs):
        raise AssertionError('Cancellation and its replay cannot prepare a task')
    with monkeypatch.context() as patch:
        patch.setattr(routes, '_prepare_assignment', forbidden)
        cancelled = route_env['client'].post('/api/assignments/cancel-launch', json=body)
        assert cancelled.status_code == 200, cancelled.text
        value = cancelled.json()
        assert value['cancelled'] is True and value['run_id'] is None
        assert value['original_effect'] == 'none'
        assert value['launch_verification']['effect_scope'] == 'request_cancellation'
        late = route_env['client'].post('/api/assignments', json=body)
        inspected = route_env['client'].post('/api/assignments/reconcile-launch', json=body)
        assert late.status_code == inspected.status_code == 200
        assert late.json()['cancelled'] is inspected.json()['cancelled'] is True
    assert _counts(route_env) == (0, 0, 1)
    changed = deepcopy(body); changed['objective'] = 'Changed original request'
    assert route_env['client'].post('/api/assignments', json=changed).status_code == 409
    fresh = deepcopy(body); fresh['idempotency_key'] = 'explicit-new-request'
    _post(route_env, fresh)
    assert _counts(route_env) == (1, 1, 2)


def test_request_cancellation_preserves_already_committed_task(route_env, tmp_path, monkeypatch):
    from core.assignment_executor import AssignmentExecutor
    body = _request(tmp_path); original = _post(route_env, body)
    async def forbidden(*args, **kwargs):
        raise AssertionError('Inspecting an applied original cannot execute again')
    monkeypatch.setattr(AssignmentExecutor, 'execute', forbidden)
    response = route_env['client'].post('/api/assignments/cancel-launch', json=body)
    assert response.status_code == 200, response.text
    assert response.json()['run_id'] == original['run_id']
    assert response.json()['assignment']['assignment']['status'] == 'completed'
    assert not response.json().get('cancelled')
    assert _counts(route_env) == (1, 1, 1)


def test_lost_cancellation_confirmation_is_original_only_recoverable(route_env, tmp_path, monkeypatch):
    body = _request(tmp_path); commit = route_env['db'].commit
    def lost():
        commit()
        raise RuntimeError('synthetic lost cancellation confirmation')
    with monkeypatch.context() as patch:
        patch.setattr(route_env['db'], 'commit', lost)
        response = route_env['client'].post('/api/assignments/cancel-launch', json=body)
    assert response.status_code == 503, response.text
    assert response.json()['detail']['verification']['effect'] == 'unknown'
    recovered = route_env['client'].post('/api/assignments/reconcile-launch', json=body)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()['cancelled'] is True
    assert _counts(route_env) == (0, 0, 1)


def test_damaged_cancellation_is_not_replaced_or_claimed_success(route_env, tmp_path):
    body = _request(tmp_path)
    first = route_env['client'].post('/api/assignments/cancel-launch', json=body)
    assert first.status_code == 200, first.text
    with route_env['factory']() as peer:
        row = peer.query(AuditLog).one()
        value = json.loads(row.metadata_json); value['result_digest'] = 'peer-corruption'
        row.metadata_json = json.dumps(value); peer.commit(); peer_material = row.metadata_json
    replay = route_env['client'].post('/api/assignments', json=body)
    assert replay.status_code == 503, replay.text
    assert _counts(route_env) == (0, 0, 1)
    with route_env['factory']() as peer:
        assert peer.query(AuditLog).one().metadata_json == peer_material


def _independent_client(env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from core.auth import get_current_user
    from core.database import get_db
    from api.assignment_routes import router
    app = FastAPI(); app.include_router(router)
    def session():
        with env['factory']() as db:
            yield db
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[get_current_user] = lambda: env['users']['lead']
    return TestClient(app)


def test_cancellation_wins_before_inflight_original_claim(route_env, tmp_path, monkeypatch):
    import asyncio, threading
    from concurrent.futures import ThreadPoolExecutor
    import api.assignment_routes as routes
    prepare = routes._prepare_assignment
    entered, release = threading.Event(), threading.Event()
    async def delayed(*args, **kwargs):
        value = await prepare(*args, **kwargs)
        entered.set()
        assert await asyncio.to_thread(release.wait, 15)
        return value
    monkeypatch.setattr(routes, '_prepare_assignment', delayed)
    body = _request(tmp_path)
    def original():
        with _independent_client(route_env) as client:
            return client.post('/api/assignments', json=body)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(original)
        try:
            assert entered.wait(15)
            with _independent_client(route_env) as client:
                cancelled = client.post('/api/assignments/cancel-launch', json=body)
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()['cancelled'] is True
        finally:
            release.set()
        late = future.result(timeout=30)
    assert late.status_code == 200, late.text
    assert late.json()['cancelled'] is True
    assert _counts(route_env) == (0, 0, 1)
    assert not list(tmp_path.rglob('*.pptx'))


def test_committed_original_wins_while_first_dispatch_is_pending(route_env, tmp_path, monkeypatch):
    import asyncio, threading
    from concurrent.futures import ThreadPoolExecutor
    from core.assignment_executor import AssignmentExecutor
    execute = AssignmentExecutor.execute
    entered, release = threading.Event(), threading.Event()
    async def delayed(executor, run_id, **kwargs):
        entered.set()
        assert await asyncio.to_thread(release.wait, 15)
        return await execute(executor, run_id, **kwargs)
    monkeypatch.setattr(AssignmentExecutor, 'execute', delayed)
    body = _request(tmp_path)
    def original():
        with _independent_client(route_env) as client:
            return client.post('/api/assignments', json=body)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(original)
        try:
            assert entered.wait(15)
            with _independent_client(route_env) as client:
                inspected = client.post('/api/assignments/cancel-launch', json=body)
            assert inspected.status_code == 200, inspected.text
            assert not inspected.json().get('cancelled')
            assert inspected.json()['assignment']['assignment']['status'] == 'planned'
        finally:
            release.set()
        applied = future.result(timeout=30)
    assert applied.status_code == 200, applied.text
    assert inspected.json()['run_id'] == applied.json()['run_id']
    assert applied.json()['assignment']['assignment']['status'] == 'completed'
    assert _counts(route_env) == (1, 1, 1)


def test_deleted_committed_target_is_not_reclassified_as_cancelled(route_env, tmp_path):
    body = _request(tmp_path); first = _post(route_env, body)
    with route_env['factory']() as peer:
        peer.delete(peer.get(GoalRun, first['run_id'])); peer.commit()
    response = route_env['client'].post('/api/assignments/cancel-launch', json=body)
    assert response.status_code == 503, response.text
    assert _counts(route_env) == (1, 0, 1)


@pytest.mark.parametrize('change', ['role', 'inactive'])
def test_cancellation_current_authority_is_claimed_before_receipt(route_env, tmp_path, monkeypatch, change):
    from core import agent_decision_write_service as decisions
    claim = decisions._claim_actor
    def changed(db, actor):
        with route_env['factory']() as peer:
            row = peer.get(User, 'lead-1')
            if change == 'role':
                row.role = 'viewer'
            else:
                row.is_active = False
            peer.commit()
        return claim(db, actor)
    monkeypatch.setattr(decisions, '_claim_actor', changed)
    response = route_env['client'].post('/api/assignments/cancel-launch', json=_request(tmp_path))
    assert response.status_code == 409, response.text
    assert response.json()['detail']['error_code'] == 'AUTHORITY_CHANGED'
    assert _counts(route_env) == (0, 0, 0)
