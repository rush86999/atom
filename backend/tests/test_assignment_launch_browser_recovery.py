"""Opt-in actual Next guided panel with mounted API/SQLite and controlled session.

The fault discards a successful server response, not the request. No authentication,
model quality, connected-provider or PostgreSQL qualification is claimed.
"""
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
from core.models import AuditLog, GoalRun
from tests.test_assignment_routes import route_env, _multi_quote_catalog

pytestmark = pytest.mark.skipif(os.getenv('ATOM_ASSIGNMENT_LAUNCH_BROWSER') != '1',
    reason='explicit isolated hosted browser world required')


def test_actual_guided_panel_recovers_lost_response_after_reload(route_env, tmp_path, monkeypatch):
    _actual_panel_recovers_original(route_env, tmp_path, monkeypatch)


def test_actual_employee_panel_recovers_lost_response_after_reload(route_env, tmp_path, monkeypatch):
    _actual_panel_recovers_original(route_env, tmp_path, monkeypatch, employee=True)


def _actual_panel_recovers_original(route_env, tmp_path, monkeypatch, *, employee=False, initial_information=False, recipient_request=None):
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from starlette.middleware.cors import CORSMiddleware
    from api.product_profile_routes import router as profile_router

    if not initial_information and recipient_request is None:
        _multi_quote_catalog(route_env, tmp_path, monkeypatch)
    proposal_calls = []
    if employee:
        async def proposal(context, **_kwargs):
            assert not initial_information, 'a source access question requires no model proposal'
            proposal_calls.append('controlled_proposal')
            return {'proposal': {'proposal_kind': 'evidence_read',
                'reason': 'Read the selected authorized source',
                'evidence_reads': [{'step_id': 'evidence-1', 'title': 'Read source',
                    'source_id': context['sources'][0]['source_id']}]},
                'source': 'controlled_proposal', 'technical_fallback': False, 'errors': []}
        monkeypatch.setattr('api.assignment_routes.propose_employee_work', proposal)
        monkeypatch.setattr('api.assignment_routes._employee_llm', lambda *_args: None)
    app = route_env['client'].app
    app.include_router(profile_router)

    @app.get('/api/auth/me')
    def identity():
        user = route_env['current']['user']
        return {'id': user.id, 'email': user.email, 'role': user.role,
                'status': user.status, 'workspace_id': user.workspace_id, 'tenant_id': user.tenant_id}

    # Backend runs on another thread: use a fresh request session, never share
    # the fixture's caller-owned session across concurrent served requests.
    from core.database import get_db
    def request_db():
        with route_env['factory']() as db:
            yield db
    app.dependency_overrides[get_db] = request_db
    sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(128)
    backend = 'http://127.0.0.1:' + str(sock.getsockname()[1])
    free = socket.socket(); free.bind(('127.0.0.1', 0)); port = free.getsockname()[1]; free.close()
    origin = f'http://127.0.0.1:{port}'
    server = uvicorn.Server(uvicorn.Config(CORSMiddleware(app,
        allow_origins=[origin], allow_credentials=True, allow_methods=['*'],
        allow_headers=['*']), log_level='warning', lifespan='off'))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    thread.start()
    root = Path(__file__).resolve().parents[2]
    frontend = root / 'frontend-nextjs'
    env = {k: os.environ[k] for k in ('PATH', 'HOME', 'TMPDIR') if k in os.environ}
    env.update(NODE_ENV='development', BACKEND_URL=backend, NEXT_PUBLIC_API_URL=backend,
        NEXT_PUBLIC_ALLOW_LOOPBACK='1', NEXTAUTH_URL=origin,
        NEXTAUTH_SECRET='isolated-assignment-browser-session', ATOM_PRODUCT_PROFILE='core',
        NEXT_PUBLIC_ATOM_PRODUCT_PROFILE='core', NEXT_TELEMETRY_DISABLED='1')
    # Existing next.config.js supports a separate output tree. The required
    # journey runner already serves its ordinary frontend in .next.
    dist_dir = ('.next-assignment-recipient-browser' if recipient_request is not None else
                '.next-initial-information-browser' if initial_information else
                '.next-employee-launch-browser' if employee else '.next-assignment-launch-browser')
    assert not (frontend / dist_dir).exists(), 'browser output tree is already owned'
    env['NEXT_DIST_DIR'] = dist_dir
    log = (tmp_path / 'frontend.log').open('w')
    process = subprocess.Popen(['node', 'node_modules/next/dist/bin/next', 'dev',
        '--webpack', '-H', '127.0.0.1', '-p', str(port)], cwd=frontend, env=env,
        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            assert process.poll() is None, 'frontend exited'
            try:
                with urlopen(origin + '/api/health', timeout=3) as response:
                    if response.status == 200: break
            except Exception: time.sleep(.5)
        else: pytest.fail('frontend health deadline')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                def open_fixture_context(user_id):
                    encoded = subprocess.check_output([
                        'node', '-e',
                        "const id=process.argv[1]; require('next-auth/jwt').encode({"
                        "secret:process.env.NEXTAUTH_SECRET,token:{id,sub:id,"
                        "backendToken:'synthetic-session'}}).then(v=>process.stdout.write(v))",
                        str(user_id),
                    ], cwd=frontend, env=env, text=True)
                    context = browser.new_context(viewport={'width': 1440, 'height': 1000})
                    context.add_cookies([{'name': 'next-auth.session-token', 'value': encoded,
                        'url': origin, 'httpOnly': True}])
                    context.add_init_script("localStorage.setItem('auth_token','synthetic-session');localStorage.setItem('onboarding_completed','true')")
                    return context

                context = open_fixture_context(route_env['current']['user'].id)
                page = context.new_page()
                if recipient_request is not None:
                    recipient_request(page, origin, open_fixture_context)
                    return
                attempts = []; lost = {}
                def discard_response(route):
                    if route.request.method != 'POST':
                        route.continue_(); return
                    attempts.append(route.request.post_data_json)
                    response = route.fetch()
                    lost['status'] = response.status
                    lost['run_id'] = response.json().get('run_id')
                    route.abort('failed')
                endpoint = '/api/assignments/from-objective' if employee else '/api/assignments'
                page.route('**' + endpoint, discard_response)
                page.goto(origin + '/assignments', wait_until='domcontentloaded', timeout=90000)
                page.get_by_test_id('assignment-objective-input').fill('Prepare the original source-backed report')
                page.get_by_test_id('assignment-deliverable-kind').select_option('presentation')
                if employee:
                    page.get_by_test_id('assignment-employee-decides-checkbox').check()
                else:
                    page.get_by_text('Advanced (optional)', exact=True).click()
                    page.get_by_label('Artifact content', exact=True).fill('Slide 1: Findings\n- Two source records\n\nSlide 2: Sources\n- multi_quote_parts.csv')
                start = page.get_by_test_id('assignment-start-button')
                expect(start).to_be_enabled(timeout=60000); start.click()
                page.get_by_text('An original task submission needs confirmation', exact=True).wait_for(timeout=60000)
                deadline = time.monotonic() + 60
                while not lost and time.monotonic() < deadline: page.wait_for_timeout(100)
                assert lost.get('status') == 200, lost
                assert len(attempts) == 1
                page.screenshot(path=str(tmp_path / 'lost-original.png'), full_page=True)
                page.reload(wait_until='domcontentloaded')
                check = page.get_by_role('button', name='Check original submission', exact=True)
                check.wait_for(timeout=60000)
                with page.expect_response(lambda r: (endpoint + '/reconcile-launch') in r.url and r.request.method == 'POST') as response:
                    check.click()
                assert response.value.status == 200
                assert response.value.json()['run_id'] == lost['run_id']
                page.get_by_text('The original task was found. No replacement was started.', exact=True).wait_for(timeout=30000)
                assert len(attempts) == 1
                with route_env['factory']() as db:
                    assert db.query(GoalRun).count() == 1
                    assert db.query(AuditLog).filter(AuditLog.id.like('assignment-launch:%')).count() == 1
                assert route_env['calls']['send'] == 0
                if employee:
                    assert len(proposal_calls) == (0 if initial_information else 1)
                    assert response.value.json()['launch_kind'] == 'employee_objective'
                initial_wait = None
                if initial_information:
                    from core.task_lifecycle import open_unresolved_questions
                    record = route_env['lifecycle'].get_task(lost['run_id'])
                    questions = open_unresolved_questions(record)
                    assert len(questions) == 1 and questions[0]['concept'] == 'source_access'
                    assert record['assignment']['sources'] == []
                    assert record['assignment']['steps'] == []
                    assert record['assignment']['budget']['idle_open']['started_at']
                    page.get_by_test_id('assignment-use-source').wait_for(timeout=30000)
                    expect(page.get_by_test_id('assignment-use-source')).to_be_disabled()
                    page.screenshot(path=str(tmp_path / 'initial-source-wait.png'), full_page=True)
                    # A controlled source becomes available later; the actual
                    # UI refresh/select/source-answer transport owns admission.
                    _multi_quote_catalog(route_env, tmp_path, monkeypatch)
                    page.get_by_role('button', name='Refresh data', exact=True).click()
                    use_source = page.get_by_test_id('assignment-use-source')
                    expect(use_source).to_be_enabled(timeout=30000)
                    source_endpoint = '/api/assignments/' + lost['run_id'] + '/sources'
                    with page.expect_response(lambda r: source_endpoint in r.url and r.request.method == 'POST') as arrived:
                        use_source.click()
                    assert arrived.value.status == 200, arrived.value.text()
                    assert questions[0]['question_id'] in arrived.value.json()['resolved_question_ids']
                    current = route_env['lifecycle'].get_task(lost['run_id'])
                    assert not any(q['question_id'] == questions[0]['question_id'] for q in open_unresolved_questions(current))
                    assert len(current['assignment']['steps']) == 1
                    assert current['assignment']['steps'][0]['status'] == 'applied'
                    repeated = context.request.post(backend + source_endpoint, data=arrived.value.request.post_data_json)
                    assert repeated.status == 200 and repeated.json()['status'] == 'already_present', repeated.text()
                    page.reload(wait_until='domcontentloaded')
                    page.get_by_test_id('assignment-detail').wait_for(timeout=30000)
                    final = route_env['lifecycle'].get_task(lost['run_id'])
                    assert len(final['assignment']['steps']) == 1
                    with route_env['factory']() as db:
                        assert db.query(GoalRun).count() == 1
                    assert not proposal_calls and route_env['calls']['send'] == 0
                    initial_wait = {'question_id': questions[0]['question_id'], 'same_task_after_source': True,
                        'actual_ui_source_answer': True, 'duplicate_source': 'already_present',
                        'read_steps': 1, 'controlled_proposal_calls': 0,
                        'business_result': 'not_certified_by_source_read'}
                page.screenshot(path=str(tmp_path / 'recovered-original.png'), full_page=True)
                (tmp_path / 'browser-result.json').write_text(json.dumps({
                    'source': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip(),
                    'run_id': lost['run_id'], 'admission_posts': len(attempts), 'goal_runs': 1,
                    'launch_receipts': 1, 'reload_recovered_original': True, 'outbound_calls': 0,
                    'launch_mode': 'employee_objective' if employee else 'guided',
                    'controlled_proposal_calls': len(proposal_calls),
                    'initial_information': initial_wait,
                    'scope': 'Actual Next panel, mounted API, SQLite, seeded source and synthetic session; not canonical authentication, model or provider proof'
                }, indent=2) + '\n')
            finally: browser.close()
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try: process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL); process.wait(timeout=5)
        log.close(); server.should_exit = True; thread.join(timeout=10); sock.close()
