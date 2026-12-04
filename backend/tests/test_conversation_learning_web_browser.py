"""Opt-in actual Learning page with scratch SQL and synthetic session transport.
Real candidate review/promotion/method routes; no model/provider or external action.
"""
import json, os, signal, socket, subprocess, threading, time
from pathlib import Path
from types import SimpleNamespace
from urllib.request import urlopen
import pytest
from sqlalchemy.orm import sessionmaker
from core.models import User, AgentRegistry, ConversationEvent
from tests.test_conversation_learning_routes import route_env, _create_candidate
pytestmark = pytest.mark.skipif(os.getenv('ATOM_LEARNING_REVIEW_BROWSER') != '1', reason='explicit owned isolated browser world required')

@pytest.mark.parametrize('confirmation',['normal','lost'])
def test_actual_learning_page_review_and_original_recovery(route_env,tmp_path,monkeypatch,confirmation):
    import uvicorn
    from fastapi import Request
    from playwright.sync_api import sync_playwright
    from starlette.middleware.cors import CORSMiddleware
    from core.world_storage_guard import assert_worlds_root_usable
    from core.database import get_db
    from core.auth import get_current_user
    from core.conversation_learning import load_candidate
    assert_worlds_root_usable(where='Learning review browser')
    outbound_attempts=[]
    connect=socket.socket.connect
    def loopback_only(sock,address):
        if isinstance(address,tuple) and address[0] not in ('127.0.0.1','localhost','::1'):
            outbound_attempts.append(True)
            raise AssertionError('External network is forbidden in this scratch fixture')
        return connect(sock,address)
    monkeypatch.setattr(socket.socket,'connect',loopback_only)
    env=route_env
    row=_create_candidate(env)['candidate']
    factory=sessionmaker(bind=env['db'].get_bind(),expire_on_commit=False)
    app=env['client'].app
    def request_db():
        with factory() as db:yield db
    app.dependency_overrides[get_db]=request_db
    def fixture_actor(request: Request):
        fixture_scope = request.headers.get('X-Learning-Fixture-Scope')
        return SimpleNamespace(id={'foreign': 'user-empty', 'viewer': 'user-viewer'}.get(
            fixture_scope, 'user-1',
        ))

    app.dependency_overrides[get_current_user] = fixture_actor
    from api.product_profile_routes import router as profile_router
    app.include_router(profile_router)
    monkeypatch.setenv('ATOM_PRODUCT_PROFILE','core')
    @app.get('/api/auth/me')
    def current_session():
        with factory() as db:
            actor=db.get(User,'user-1')
            return {**{key:getattr(actor,key) for key in ('id','email','role','status','workspace_id','tenant_id','first_name','last_name')},
                    'onboarding_completed':True}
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
        NEXTAUTH_SECRET='synthetic-isolated-task-web-session', ATOM_PRODUCT_PROFILE='core',
        NEXT_PUBLIC_ATOM_PRODUCT_PROFILE='core', NEXT_TELEMETRY_DISABLED='1')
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
            "require('next-auth/jwt').encode({secret:process.env.NEXTAUTH_SECRET,token:{id:'user-1',sub:'user-1',backendToken:'synthetic-session'}}).then(v=>process.stdout.write(v))"],
            cwd=frontend, env=frontend_env, text=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                context = browser.new_context(viewport={'width':1440, 'height':1000})
                context.add_cookies([{'name':'next-auth.session-token', 'value':encoded,
                    'url':origin, 'httpOnly':True}])
                context.add_init_script("localStorage.setItem('auth_token','synthetic-session')")
                page = context.new_page()
                writes=[]
                page.on('request',lambda request:writes.append(request.url)
                    if request.method=='POST' and '/api/conversation-learning/candidates' in request.url else None)
                page.goto(origin+'/learning?thread=thread-1&source_kind=email',wait_until='domcontentloaded',timeout=90000)
                confirm=page.get_by_test_id('learning-confirm')
                confirm.wait_for(timeout=45000)
                assert confirm.is_enabled()
                page.get_by_test_id('learning-proposed-lesson').scroll_into_view_if_needed()
                page.screenshot(path=str(tmp_path/'learning-before-review.png'))
                lost={}
                pattern='**/api/conversation-learning/candidates/*/confirm'
                if confirmation=='lost':
                    def lose(route):
                        response=route.fetch()
                        lost['status']=response.status
                        route.abort('failed')
                    page.route(pattern,lose)
                confirm.click()
                if confirmation=='lost':
                    page.get_by_role('button',name='Check original change',exact=True).wait_for(timeout=15000)
                    assert lost.get('status')==200,lost
                    assert page.get_by_test_id('learning-reject').is_disabled()
                    assert page.get_by_test_id('learning-revise').is_disabled()
                    page.unroute(pattern)
                    page.get_by_role('button',name='Check original change',exact=True).click()
                page.wait_for_function("!document.querySelector('[data-testid=learning-promote]')?.disabled",timeout=15000)
                with factory() as db:
                    assert load_candidate(db,'thread-1',row['candidate_id']).status=='confirmed'
                    assert db.query(ConversationEvent).filter(ConversationEvent.kind=='learning_candidate_confirmed').count()==1
                assert len([url for url in writes if url.endswith('/confirm')])==1
                page.reload(wait_until='domcontentloaded')
                page.get_by_test_id('learning-promote').wait_for(timeout=30000)
                page.wait_for_function("!document.querySelector('[data-testid=learning-promote]')?.disabled",timeout=15000)
                assert len([url for url in writes if url.endswith('/confirm')])==1
                page.get_by_test_id('learning-promote').click()
                page.get_by_test_id('learning-apply').wait_for(timeout=15000)
                with factory() as db:
                    current=load_candidate(db,'thread-1',row['candidate_id'])
                    assert current.status=='promoted'
                    lesson_id=current.promoted_entry_id
                    assert len(db.get(AgentRegistry,'agent-1').configuration['learning']['log'])==1
                page.reload(wait_until='domcontentloaded')
                page.get_by_test_id('learning-apply').wait_for(timeout=30000)
                page.get_by_test_id('learning-apply-quantity').fill('2')
                page.get_by_test_id('learning-apply-unit_price').fill('7.50')
                page.get_by_test_id('learning-apply-button').click()
                page.get_by_test_id('learning-apply-result').wait_for(timeout=15000)
                assert page.get_by_test_id('learning-apply-result').inner_text()=='15 USD'
                assert len([url for url in writes if url.endswith('/promote')])==1
                page.get_by_test_id('learning-apply-result').scroll_into_view_if_needed()
                page.screenshot(path=str(tmp_path/'learning-method-result.png'))
                with factory() as db:
                    assert load_candidate(db,'thread-1',row['candidate_id']).promoted_entry_id==lesson_id
                    assert db.query(ConversationEvent).filter(ConversationEvent.kind=='learning_candidate_promoted').count()==1
                correction_verified = False
                if confirmation == 'normal':
                    page.get_by_test_id('learning-revise').press('Enter')
                    lesson = page.get_by_test_id('learning-edit-lesson')
                    original_lesson = lesson.input_value()
                    lesson.press('End')
                    lesson.press('Space')
                    lesson.press('x')
                    assert lesson.input_value() != original_lesson
                    with page.expect_response(
                        lambda response: response.request.method == 'POST'
                        and '/api/conversation-learning/candidates/' in response.url
                        and '/revise' in response.url,
                        timeout=15000,
                    ) as revision:
                        page.get_by_test_id('learning-revise-save').press('Enter')
                    assert revision.value.status == 200
                    revised = revision.value.json()
                    assert revised['review']['revision'] == 2
                    assert revised['review']['status'] == 'review_ready'
                    assert revised['review_ready'] is True
                    page.get_by_text(
                        'Revision 2 saved (review ready). The previous confirmation was cleared; '
                        'confirm this revision again before promotion.',
                        exact=True,
                    ).wait_for(timeout=15000)
                    assert page.get_by_test_id('learning-promote').is_disabled()
                    with factory() as db:
                        current = load_candidate(db, 'thread-1', row['candidate_id'])
                        assert current.revision == 2
                        assert current.confirmed_revision is None
                        assert current.status == 'review_ready'
                    page.get_by_test_id('learning-confirm').press('Enter')
                    page.wait_for_function(
                        "!document.querySelector('[data-testid=learning-promote]')?.disabled",
                        timeout=15000,
                    )
                    page.get_by_test_id('learning-promote').press('Enter')
                    page.get_by_test_id('learning-apply').wait_for(timeout=15000)
                    with factory() as db:
                        current = load_candidate(db, 'thread-1', row['candidate_id'])
                        assert current.revision == current.confirmed_revision == 2
                        assert current.status == 'promoted'
                        assert current.promoted_entry_id != lesson_id
                        assert db.query(ConversationEvent).filter(
                            ConversationEvent.kind == 'learning_candidate_revised').count() == 1
                    assert len([url for url in writes if url.endswith('/confirm')]) == 2
                    assert len([url for url in writes if url.endswith('/promote')]) == 2
                    correction_verified = True
                history_verified = False
                if correction_verified:
                    history_path = f"/api/conversation-learning/candidates/{row['candidate_id']}/history"
                    with factory() as db:
                        before_history = db.query(ConversationEvent).count()

                    with page.expect_response(
                        lambda response: history_path in response.url and response.request.method == 'GET',
                    ) as history:
                        page.get_by_test_id('learning-history-toggle').press('Enter')
                    assert history.value.status == 200
                    revisions = history.value.json()
                    assert revisions['coverage']['returned'] >= 5
                    assert {event['revision'] for event in revisions['events']} == {1, 2}
                    page.get_by_test_id('learning-history-event').first.wait_for(timeout=15000)
                    assert page.get_by_test_id('learning-history-toggle').get_attribute('aria-expanded') == 'true'

                    export_path = history_path + '/export'
                    with page.expect_download() as download:
                        page.get_by_test_id('learning-history-export').press('Enter')
                    assert download.value.suggested_filename == 'learning-revision-history.json'
                    exported = json.loads(download.value.path().read_text())
                    assert exported['events'] == revisions['events']
                    assert exported['coverage']['history_complete'] is True
                    assert exported['read_only'] is True
                    assert exported['signatures']['present'] is False

                    for scope, code in (('foreign', 404), ('viewer', 403)):
                        for path in (history_path, export_path):
                            refused = page.request.get(
                                backend + path,
                                params={'thread_id': 'thread-1', 'source_kind': 'email'},
                                headers={'X-Learning-Fixture-Scope': scope},
                            )
                            assert refused.status == code
                            assert 'events' not in refused.json() and 'coverage' not in refused.json()
                            assert 'content-disposition' not in refused.headers
                    with factory() as db:
                        assert db.query(ConversationEvent).count() == before_history
                    history_verified = True
                assert not outbound_attempts
                (tmp_path/'learning-browser.json').write_text(json.dumps({
                    'source':subprocess.check_output(['git','rev-parse','--short=12','HEAD'],cwd=root,text=True).strip(),
                    'case':confirmation,'confirm_posts':2 if correction_verified else 1,
                    'confirm_events':2 if correction_verified else 1,
                    'promote_posts':2 if correction_verified else 1,'initial_lessons':1,
                    'keyboard_correction_and_renewed_review':correction_verified,
                    'keyboard_history_export_and_current_access':history_verified,
                    'reload_confirmed_and_promoted':True,'explicit_original_readback':confirmation=='lost',
                    'typed_method_result':'15 USD','identity_transport':'synthetic','model_provider_calls':0,
                    'generated_code_execution':False,'live_source':False,'external_connect_attempts':len(outbound_attempts)},indent=2)+'\n')
            except Exception:
                page.screenshot(path=str(tmp_path/'failure.png'))
                (tmp_path/'failure.html').write_text(page.content())
                raise
            finally:
                browser.close()
    finally:
        if process.poll() is None:
            os.killpg(process.pid,signal.SIGTERM)
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=5)
        log.close();server.should_exit=True;thread.join(timeout=10)
        backend_socket.close()
