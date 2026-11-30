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

@pytest.mark.parametrize('auth_mode',['nextauth','legacy_bearer','legacy_cookie'])
@pytest.mark.parametrize('delivery',['normal','lost'])
def test_actual_proposal_creation_reload_and_intent_lookup(route_env,tmp_path,monkeypatch,delivery,auth_mode):
    import uvicorn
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
    factory=sessionmaker(bind=env['db'].get_bind(),expire_on_commit=False)
    app=env['client'].app
    def request_db():
        with factory() as db:yield db
    app.dependency_overrides[get_db]=request_db
    from fastapi import Request, HTTPException
    def controlled_actor(request: Request):
        if request.headers.get('authorization') != 'Bearer synthetic-session':
            raise HTTPException(status_code=401, detail='Scratch identity transport unavailable')
        return SimpleNamespace(id='user-1')
    app.dependency_overrides[get_current_user]=controlled_actor
    # The deliberate newer peer request uses the same admitted scratch actor.
    env['client'].headers['Authorization']='Bearer synthetic-session'
    from api.product_profile_routes import router as profile_router
    app.include_router(profile_router)
    monkeypatch.setenv('ATOM_PRODUCT_PROFILE','core')
    @app.get('/api/auth/me')
    def current_session(request: Request):
        controlled_actor(request)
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
    frontend_env.update(NODE_ENV='development', BACKEND_URL=backend, NEXT_PUBLIC_API_URL=origin if auth_mode=='legacy_cookie' else backend,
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
                if auth_mode=='nextauth':
                    context.add_cookies([{'name':'next-auth.session-token', 'value':encoded,
                        'url':origin, 'httpOnly':True}])
                else:
                    context.add_cookies([{'name':'auth_token','value':'synthetic-session','url':origin}])
                if auth_mode!='legacy_cookie':
                    context.add_init_script("localStorage.setItem('auth_token','synthetic-session')")
                page = context.new_page()
                writes=[]
                page.on('request',lambda request:writes.append(request.url)
                    if request.method=='POST' and '/api/conversation-learning/candidates' in request.url else None)
                page.goto(origin+'/learning?thread=thread-1&source_kind=email',wait_until='domcontentloaded',timeout=90000)
                page.get_by_test_id('learning-employee-select').wait_for(timeout=45000)
                page.get_by_test_id('learning-employee-select').select_option('agent-1')
                page.get_by_test_id('learning-lesson-input').fill('Use the retained proposal source.')
                page.get_by_test_id('learning-column-1').fill('Price')
                lost={}
                pattern='**/api/conversation-learning/candidates'
                if delivery=='lost':
                    def lose(route):
                        if route.request.method!='POST':
                            route.continue_();return
                        response=route.fetch()
                        lost['status']=response.status
                        lost['candidate_id']=response.json()['candidate']['candidate_id']
                        route.abort('failed')
                    page.route(pattern,lose)
                page.get_by_test_id('learning-draft-button').click()
                if delivery=='lost':
                    page.get_by_role('button',name='Check original change',exact=True).wait_for(timeout=15000)
                    assert lost.get('status')==200,lost
                    pending=page.evaluate("JSON.parse(sessionStorage.getItem('atom.learning.proposal.pending.v1'))")
                    assert sorted(pending)==['agentId','operationId','scope']
                    assert 'Use the retained' not in json.dumps(pending)
                    page.unroute(pattern)
                    _create_candidate(env,lesson='Unrelated newer proposal.')
                    page.reload(wait_until='domcontentloaded')
                    button=page.get_by_role('button',name='Check original change',exact=True)
                    button.wait_for(timeout=45000)
                    button.click()
                    page.get_by_text('Current candidate loaded. Review its saved state before another change.',exact=True).wait_for(timeout=15000)
                    page.wait_for_function("sessionStorage.getItem('atom.learning.proposal.pending.v1') === null",timeout=15000)
                    assert page.evaluate("sessionStorage.getItem('atom.learning.proposal.pending.v1')") is None
                else:
                    page.get_by_test_id('learning-proposed-lesson').wait_for(timeout=15000)
                    page.reload(wait_until='domcontentloaded')
                page.get_by_test_id('learning-proposed-lesson').wait_for(timeout=45000)
                assert page.get_by_test_id('learning-proposed-lesson').inner_text()=='Use the retained proposal source.'
                assert len([url for url in writes if url.endswith('/candidates')])==1,writes
                with factory() as db:
                    rows=db.query(ConversationEvent).filter(ConversationEvent.kind=='learning_candidate_created').all()
                    ours=[json.loads(row.payload_json) for row in rows if json.loads(row.payload_json)['candidate']['proposed_lesson']=='Use the retained proposal source.']
                    assert len(ours)==1
                    original=ours[0]['candidate']
                    assert ours[0]['proposal_intent']['operation_id']
                    assert original['created_by']=='user-1'
                    if delivery=='lost':assert original['candidate_id']==lost['candidate_id']
                page.screenshot(path=str(tmp_path/'proposal-recovered.png'))
                assert not outbound_attempts
                (tmp_path/'proposal-browser.json').write_text(json.dumps({
                    'source':subprocess.check_output(['git','rev-parse','--short=12','HEAD'],cwd=root,text=True).strip(),
                    'case':delivery,'auth_mode':auth_mode,'creation_posts':1,'original_created_events':1,
                    'reload':True,'original_intent_get':delivery=='lost',
                    'newer_unrelated_candidate_ignored':delivery=='lost',
                    'identity_transport':'synthetic','model_provider_calls':0,
                    'generated_code_execution':False,'external_connect_attempts':len(outbound_attempts)},indent=2)+'\n')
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
