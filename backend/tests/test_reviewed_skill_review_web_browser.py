"""Opt-in real Agents/Fixes page, scratch DB and synthetic authentication.
Real review/list/apply routers; import scanner controlled. No generated code runs.
"""
import json, os, signal, socket, subprocess, threading, time
from pathlib import Path
from urllib.request import urlopen
import pytest
from core.models import AuditLog, SkillExecution
from tests.test_reviewed_executable_skill import review_env, _reviewed_env, _autodev_client, _pending_candidate
pytestmark = pytest.mark.skipif(os.getenv('ATOM_SKILL_REVIEW_BROWSER') != '1', reason='owned isolated browser world required')

@pytest.mark.parametrize('confirmation', ['normal', 'lost'])
def test_real_agents_page_review_recovery(review_env, tmp_path, confirmation):
    import uvicorn
    from playwright.sync_api import sync_playwright
    from starlette.middleware.cors import CORSMiddleware
    from core.world_storage_guard import assert_worlds_root_usable
    from core.auto_dev.models import SkillCandidate
    assert_worlds_root_usable(where='reviewed skill browser')
    env = review_env
    code = '# complete review material\n' + '# retained line\n' * 180 + '# END_REVIEW_MATERIAL\n'
    row = _pending_candidate(env, code=code, name='browser_review')
    app = _autodev_client(env, user=env['user']).app
    from api.product_profile_routes import router as profile_router
    app.include_router(profile_router)
    @app.get('/api/auth/me')
    def current_session():
        return {'id':'reviewer', 'email':'reviewer@example.invalid', 'role':'workspace_admin', 'status':'active',
                'workspace_id':env['workspace'].id, 'tenant_id':env['tenant'].id,
                'onboarding_completed':True}
    @app.get('/api/agents/')
    def agents():
        return {'success':True, 'data':[]}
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
    served_app = CORSMiddleware(app, allow_origins=[origin],
        allow_credentials=True, allow_methods=['*'], allow_headers=['*'])
    server = uvicorn.Server(uvicorn.Config(served_app, log_level='warning', lifespan='off'))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [backend_socket]}, daemon=True)
    thread.start()
    frontend_env = {key: os.environ[key] for key in ('PATH', 'HOME', 'TMPDIR') if key in os.environ}
    frontend_env.update(NODE_ENV='development', BACKEND_URL=backend, NEXT_PUBLIC_API_URL=backend,
        NEXT_PUBLIC_ALLOW_LOOPBACK='1', NEXTAUTH_URL=origin,
        NEXTAUTH_SECRET='synthetic-isolated-task-web-session', ATOM_PRODUCT_PROFILE='full',
        NEXT_PUBLIC_ATOM_PRODUCT_PROFILE='full', NEXT_TELEMETRY_DISABLED='1')
    log = (tmp_path / 'frontend.log').open('w')
    process = subprocess.Popen(['node', 'node_modules/next/dist/bin/next', 'dev',
        '--webpack', '-H', '127.0.0.1', '-p', str(frontend_port)], cwd=frontend,
        env=frontend_env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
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
            "require('next-auth/jwt').encode({secret:process.env.NEXTAUTH_SECRET,token:{id:'reviewer',sub:'reviewer',backendToken:'synthetic-session'}}).then(v=>process.stdout.write(v))"],
            cwd=frontend, env=frontend_env, text=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                context = browser.new_context(viewport={'width':1440, 'height':1000})
                context.add_cookies([{'name':'next-auth.session-token', 'value':encoded,
                    'url':origin, 'httpOnly':True}])
                context.add_init_script("localStorage.setItem('auth_token','synthetic-session')")
                page = context.new_page()
                decisions = []
                def observe(request):
                    if request.method == 'POST' and '/skills/' in request.url:
                        decisions.append(request.url)
                page.on('request', observe)
                page.goto(origin + '/agents', wait_until='domcontentloaded', timeout=90000)
                page.get_by_role('button', name='Fixes', exact=True).click(timeout=60000)
                page.get_by_role('button', name='Show proposed code', exact=True).click(timeout=30000)
                assert 'END_REVIEW_MATERIAL' in page.locator('pre').inner_text()
                lost = {}
                if confirmation == 'lost':
                    def lose(route):
                        response = route.fetch()
                        lost['status'] = response.status
                        route.abort('failed')
                    page.route('**/api/autodev/skills/*/approve?*', lose)
                page.get_by_role('button', name='Approve', exact=True).click()
                if confirmation == 'lost':
                    page.get_by_role('button', name='Check original decision', exact=True).wait_for(timeout=15000)
                    assert lost.get('status') == 200
                    original = list(decisions)
                    page.reload(wait_until='domcontentloaded')
                    page.get_by_role('button', name='Fixes', exact=True).click(timeout=30000)
                    page.get_by_role('button', name='Check original decision', exact=True).wait_for(timeout=15000)
                    assert decisions == original, 'reload must not replay a mutation'
                    page.unroute('**/api/autodev/skills/*/approve?*')
                    page.get_by_role('button', name='Check original decision', exact=True).click()
                page.get_by_role('button', name='Apply', exact=True).wait_for(timeout=15000)
                apply_bounds = page.get_by_role('button', name='Apply', exact=True).bounding_box()
                assert apply_bounds and apply_bounds['x'] + apply_bounds['width'] <= 1440, 'review action must fit the visible page'
                with env['factory']() as db:
                    assert db.query(AuditLog).count() == 1
                    assert db.get(SkillCandidate, row.id).validation_status == 'validated'
                    assert db.query(SkillExecution).count() == 0
                approval_urls = [u for u in decisions if '/approve?' in u]
                assert len(approval_urls) == (2 if confirmation == 'lost' else 1)
                assert len(set(approval_urls)) == 1
                page.screenshot(path=str(tmp_path / 'review-before-separate-apply.png'))
                held_apply = {}
                page.route('**/api/autodev/skills/*/apply', lambda route: held_apply.update(route=route))
                page.get_by_role('button', name='Apply', exact=True).click()
                page.get_by_role('button', name='Applying…', exact=True).wait_for(timeout=5000)
                applying_bounds = page.get_by_role('button', name='Applying…', exact=True).bounding_box()
                assert applying_bounds and applying_bounds['x'] + applying_bounds['width'] <= 1440, 'pending review action must fit the visible page'
                held_apply['route'].continue_()
                page.get_by_text('Reviewed skill applied as a typed prompt skill. Proposed code was not executed.', exact=True).wait_for(timeout=20000)
                with env['factory']() as db:
                    assert db.get(SkillCandidate, row.id).validation_status == 'promoted'
                    # The existing registry represents imports in SkillExecution;
                    # an import row is not a generated-code execution.
                    imported = db.query(SkillExecution).one()
                    assert imported.skill_source == 'community'
                    assert imported.input_params['skill_type'] == 'prompt_only'
                    assert imported.sandbox_enabled is False
                    assert imported.execution_seconds == 0
                    assert imported.output_result is None
                (tmp_path / 'review-browser.json').write_text(json.dumps({
                    'source':subprocess.check_output(['git','rev-parse','--short=12','HEAD'],cwd=root,text=True).strip(),
                    'case':confirmation, 'complete_code_visible':True, 'approval_posts':len(approval_urls),
                    'same_original_operation':len(set(approval_urls))==1, 'review_audit_rows':1,
                    'separate_prompt_apply':True, 'generated_code_executed':False,
                    'auth_simulated':True, 'scanner_simulated':True}, indent=2)+'\n')
            except Exception:
                page.screenshot(path=str(tmp_path / 'failure.png'))
                (tmp_path / 'failure.html').write_text(page.content())
                raise
            finally:
                browser.close()
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try: process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL); process.wait(timeout=5)
        log.close(); server.should_exit=True; thread.join(timeout=10)
        backend_socket.close()
