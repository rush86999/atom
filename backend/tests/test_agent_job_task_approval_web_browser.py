"""Opt-in actual Next approval acknowledgement with controlled model transport.

Seeded synthetic session, scratch database, real mounted run/decision routers.
This is not live authentication or model-quality acceptance.
"""
import asyncio
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time
from urllib.request import urlopen

import pytest

from core.models import AgentJob, AgentExecution, User
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client

pytestmark = pytest.mark.skipif(os.getenv('ATOM_TASK_APPROVAL_BROWSER') != '1',
    reason='explicit owned isolated browser world required')


@pytest.mark.parametrize("confirmation", ["normal", "lost", "notice"])
def test_actual_widget_acknowledges_before_agent_transport_finishes(
        approval_world, monkeypatch, tmp_path, confirmation):
    import uvicorn
    import core.generic_agent as generic
    from core.auth import get_current_user
    from core.world_storage_guard import assert_worlds_root_usable
    from playwright.sync_api import sync_playwright
    from starlette.middleware.cors import CORSMiddleware

    assert_worlds_root_usable(where='task approval browser acknowledgement')
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
    state.app.dependency_overrides[get_current_user] = lambda: state.actors['member-1']
    from api.product_profile_routes import router as profile_router
    state.app.include_router(profile_router)

    @state.app.get('/api/auth/me')
    def current_session():
        with state.SessionLocal() as db:
            actor = db.get(User, 'member-1')
            return {key: getattr(actor, key) for key in ('id', 'email', 'role',
                'status', 'tenant_id', 'workspace_id', 'first_name', 'last_name')}

    entered, release = threading.Event(), threading.Event()
    step = generic.GenericAgent._react_step

    async def blocked(*args, **kwargs):
        entered.set()
        while not release.is_set():
            await asyncio.sleep(.01)
        return await step(*args, **kwargs)

    monkeypatch.setattr(generic.GenericAgent, '_react_step', blocked)
    if confirmation == 'notice':
        from api import agent_routes
        async def failed_notice(*args, **kwargs):
            raise ConnectionError('Controlled post-commit notice failure')
        monkeypatch.setattr(agent_routes, '_broadcast_agent_outcome', failed_notice)
    root = Path(__file__).resolve().parents[2]
    frontend = root / 'frontend-nextjs'
    assert not (frontend / '.next').is_symlink()
    backend_socket = socket.socket()
    backend_socket.bind(('127.0.0.1', 0)); backend_socket.listen(128)
    backend_port = backend_socket.getsockname()[1]
    free = socket.socket(); free.bind(('127.0.0.1', 0))
    frontend_port = free.getsockname()[1]; free.close()
    origin = f'http://127.0.0.1:{frontend_port}'
    backend = f'http://127.0.0.1:{backend_port}'
    served_app = CORSMiddleware(state.app, allow_origins=[origin],
        allow_credentials=True, allow_methods=['*'], allow_headers=['*'])
    server = uvicorn.Server(uvicorn.Config(served_app, log_level='warning', lifespan='off'))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [backend_socket]}, daemon=True)
    thread.start()
    env = {key: os.environ[key] for key in ('PATH', 'HOME', 'TMPDIR') if key in os.environ}
    env.update(NODE_ENV='development', BACKEND_URL=backend, NEXT_PUBLIC_API_URL=backend,
        NEXT_PUBLIC_ALLOW_LOOPBACK='1', NEXTAUTH_URL=origin,
        NEXTAUTH_SECRET='synthetic-isolated-task-web-session', ATOM_PRODUCT_PROFILE='core',
        NEXT_PUBLIC_ATOM_PRODUCT_PROFILE='core', NEXT_TELEMETRY_DISABLED='1')
    log = (tmp_path / 'frontend.log').open('w')
    process = subprocess.Popen(['node', 'node_modules/next/dist/bin/next', 'dev',
        '--webpack', '-H', '127.0.0.1', '-p', str(frontend_port)], cwd=frontend,
        env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            assert process.poll() is None, 'isolated frontend exited'
            try:
                with urlopen(origin + '/api/health', timeout=3) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(.5)
        else:
            pytest.fail('isolated frontend did not become healthy')
        encoded = subprocess.check_output(['node', '-e',
            "require('next-auth/jwt').encode({secret:process.env.NEXTAUTH_SECRET,token:{id:'member-1',sub:'member-1',backendToken:'synthetic-session'}}).then(v=>process.stdout.write(v))"],
            cwd=frontend, env=env, text=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                context = browser.new_context(viewport={'width':1440, 'height':1000})
                context.add_cookies([{'name':'next-auth.session-token', 'value':encoded,
                    'url':origin, 'httpOnly':True}])
                context.add_init_script("localStorage.setItem('auth_token','synthetic-session')")
                page = context.new_page()
                responses = []
                page.on('response', lambda response: responses.append(response)
                    if response.request.method == 'POST' and response.url.endswith('/approvals/' + action_id) else None)
                page.goto(origin + '/settings', wait_until='domcontentloaded', timeout=90000)
                page.get_by_role('button', name='Messages — review needed', exact=True).click(timeout=60000)
                approve = page.get_by_role('button', name='Approve', exact=True)
                approve.wait_for(timeout=30000)
                lost = {}
                if confirmation == 'lost':
                    def lose_confirmation(route):
                        response = route.fetch()
                        lost['server_status'] = response.status
                        route.abort('failed')
                    page.route('**/api/agents/approvals/' + action_id, lose_confirmation)
                approve.click()
                assert entered.wait(10), 'actual decision did not dispatch controlled transport'
                page.wait_for_timeout(1500)
                with state.SessionLocal() as db:
                    running = db.get(AgentJob, job_id).status
                capture = {'source':subprocess.check_output(['git','rev-parse','--short=12','HEAD'],cwd=root,text=True).strip(),
                    'scope':'actual Next widget, seeded session, mounted API, blocked controlled transport',
                    'decision_response_before_release':bool(responses), 'job_status_before_release':running,
                    'model_completions_before_release':len(calls),
                    'approval_banner_before_release':page.get_by_text('Approval Required', exact=True).count() > 0}
                page.screenshot(path=str(tmp_path / 'decision-before-release.png'))
                (tmp_path / 'acknowledgement.json').write_text(json.dumps(capture, indent=2) + '\n')
                if confirmation == 'lost':
                    assert lost.get('server_status') == 200, lost
                    assert not responses, capture
                    page.get_by_text('Decision confirmation unavailable', exact=True).wait_for(timeout=5000)
                    assert page.get_by_role('button', name='Approve', exact=True).is_disabled()
                    assert page.get_by_role('button', name='Reject', exact=True).is_disabled()
                else:
                    assert responses, capture
                    assert responses[0].status == 200
                    assert not capture['approval_banner_before_release'], capture
                    page.get_by_text('Permission recorded. Your original task is continuing; completion is not yet confirmed.', exact=True).wait_for(timeout=3000)
                assert running == 'running' and not calls
                page.get_by_test_id('agent-job-wait-panel').wait_for(timeout=3000)
                assert page.get_by_test_id('agent-job-status').inner_text() == 'Working'
                # Reload while transport is still blocked. Only a GET may
                # recover the original job; no decision/start is re-sent.
                page.reload(wait_until='domcontentloaded')
                page.get_by_role('button', name='Open ATOM Assistant', exact=True).click(timeout=30000)
                page.get_by_test_id('agent-job-wait-panel').wait_for(timeout=10000)
                page.wait_for_function("document.querySelector('[data-testid=agent-job-status]')?.textContent === 'Working'", timeout=10000)
                assert not calls
                release.set()
                for _ in range(200):
                    with state.SessionLocal() as db:
                        if db.get(AgentJob, job_id).status == 'success':
                            break
                    page.wait_for_timeout(25)
                with state.SessionLocal() as db:
                    assert db.get(AgentJob, job_id).status == 'success'
                    assert db.get(AgentExecution, execution_id).status == 'success'
                    assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
                assert len(calls) == 1
                page.reload(wait_until='domcontentloaded')
                page.get_by_role('button', name='Open ATOM Assistant', exact=True).click(timeout=30000)
                page.get_by_test_id('agent-job-wait-panel').wait_for(timeout=10000)
                page.get_by_text('Reviewed task complete', exact=True).wait_for(timeout=10000)
                assert page.get_by_test_id('agent-job-status').inner_text() == 'Completed'
                assert len(calls) == 1
                (tmp_path / 'completion.json').write_text(json.dumps({
                    'source':capture['source'], 'case':confirmation,
                    'job_id':job_id, 'execution_id':execution_id,
                    'model_completions':len(calls), 'completed_result_visible_after_reload':True,
                    'late_notice_fault':confirmation == 'notice',
                }, indent=2) + '\n')
            finally:
                release.set()
                browser.close()
    finally:
        release.set()
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL); process.wait(timeout=5)
        log.close(); server.should_exit = True; thread.join(timeout=10)
        backend_socket.close()
