"""Opt-in real Canvas feedback with synthetic identity and retained chat output."""
import json, os, signal, socket, subprocess, threading, time
from pathlib import Path
from types import SimpleNamespace
from urllib.request import urlopen
import pytest
from fastapi import FastAPI, Request, HTTPException
from core.models import User, CanvasContext, AgentFeedback, AuditLog
from tests.test_agent_feedback_canvas_mirror_contract import mirrors
from tests.test_agent_feedback_public_surfaces import surfaces, feedback_world

pytestmark = pytest.mark.skipif(os.getenv('ATOM_FEEDBACK_BROWSER') != '1', reason='explicit owned isolated browser world required')

@pytest.mark.parametrize('auth_mode', ['nextauth', 'legacy_bearer', 'legacy_cookie'])
@pytest.mark.parametrize('delivery', ['normal', 'lost'])
def test_actual_canvas_feedback_and_clear(mirrors, tmp_path, monkeypatch, auth_mode, delivery, surface="canvas", step_material="thought"):
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from core.world_storage_guard import assert_worlds_root_usable
    from core.database import get_db
    from core.auth import get_current_user
    from api import agent_routes, reasoning_routes, canvas_routes, product_profile_routes
    assert_worlds_root_usable(where='feedback browser')
    world, _ = mirrors
    with world.Session() as db:
        context = db.get(CanvasContext, 'own-context')
        context.current_state = {**context.current_state, 'chat_session_id': 'feedback-session'}
        db.commit()
    if surface == 'audit':
        from core.models import AgentExecution, AgentReasoningStep, TokenUsage
        from api.audit_routes import EXECUTION_START
        with world.Session() as db:
            for table in [AgentExecution.__table__, AgentReasoningStep.__table__, TokenUsage.__table__]:
                table.create(db.get_bind(), checkfirst=True)
            db.add(AgentExecution(id='own-execution', agent_id='own-agent', tenant_id='account-own', workspace_id='workspace-own', status='completed'))
            db.add(AgentReasoningStep(id='opaque-step-not-agent-run', execution_id='own-execution', tenant_id='account-own', step_number=4, step_type='thought' if step_material == 'thought' else 'action', thought='Synthetic retained thought' if step_material == 'thought' else None,
                action=None if step_material == 'thought' else {'tool':'synthetic-read','params':{'key':'value','quantity':3.0}},
                observation=None if step_material == 'thought' else 'Later observation'))
            db.add(AuditLog(id='owned-execution-start', event_type='agent_action', action=EXECUTION_START,
                security_level='low', threat_level='none', user_id='reviewer', tenant_id='account-own',
                workspace_id='workspace-own', resource='own-agent', description='Synthetic original run',
                metadata_json=json.dumps({'agent_id':'own-agent','agent_execution_id':'own-execution'}), success=True))
            db.commit()
    app = FastAPI()
    def request_db():
        with world.Session() as db: yield db
    def actor(request: Request):
        if request.headers.get('authorization') != 'Bearer synthetic-session':
            raise HTTPException(401, 'Scratch identity unavailable')
        with world.Session() as db:
            row = db.get(User, 'reviewer')
            return SimpleNamespace(**{key:getattr(row,key) for key in ('id','email','role','status','is_active','workspace_id','tenant_id','first_name','last_name')})
    app.dependency_overrides[get_db] = request_db
    app.dependency_overrides[get_current_user] = actor
    @app.get('/api/auth/me')
    def me(request: Request):
        return {**vars(actor(request)), 'onboarding_completed': True}
    @app.get('/api/canvas/own-canvas')
    def document():
        return {'canvas_id':'own-canvas','title':'Feedback qualification','canvas_type':'document','content':{'text':'Synthetic document'},'version':1}
    @app.get('/api/canvas/own-canvas/context')
    def context(request: Request):
        current = actor(request)
        with world.Session() as db:
            row = db.get(CanvasContext, 'own-context')
            assert row.user_id == current.id and row.tenant_id == current.tenant_id
            return {'current_state':row.current_state}
    @app.get('/api/chat/history/feedback-session')
    def history():
        return {'messages':[{'message':'Synthetic question','response':{'message':'Synthetic answer'},'timestamp':'2026-11-30T12:00:00Z'}]}
    @app.get('/api/chat/trace/feedback-session')
    def trace(): return {'runs':[], 'session_id':'feedback-session'}
    @app.get('/api/canvas/own-canvas/agents')
    def hires(): return {'agents':[]}
    if surface == 'audit':
        from api import audit_routes
        @app.get('/api/agents/')
        def own_agent_list(request: Request):
            actor(request)
            return {'data':[{'id':'own-agent','name':'Synthetic audit agent','category':'operations','status':'student','description':'Synthetic original subject'}]}
        app.include_router(audit_routes.router)
    app.include_router(agent_routes.router); app.include_router(reasoning_routes.router)
    app.include_router(canvas_routes.router); app.include_router(product_profile_routes.router)
    root = Path(__file__).resolve().parents[2]; frontend = root/'frontend-nextjs'
    outbound=[]; original_connect=socket.socket.connect
    def local_only(sock,address):
        if isinstance(address,tuple) and address[0] not in ('127.0.0.1','localhost','::1'):
            outbound.append('python'); raise AssertionError('External network forbidden')
        return original_connect(sock,address)
    monkeypatch.setattr(socket.socket,'connect',local_only)
    backend_socket=socket.socket(); backend_socket.bind(('127.0.0.1',0)); backend_socket.listen(128)
    backend=f'http://127.0.0.1:{backend_socket.getsockname()[1]}'
    free=socket.socket(); free.bind(('127.0.0.1',0)); port=free.getsockname()[1];free.close()
    origin=f'http://127.0.0.1:{port}'
    server=uvicorn.Server(uvicorn.Config(app,log_level='warning',lifespan='off'))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[backend_socket]},daemon=True);thread.start()
    env={k:os.environ[k] for k in ('PATH','HOME','TMPDIR') if k in os.environ}
    env.update(NODE_ENV='development',BACKEND_URL=backend,NEXT_PUBLIC_API_URL=origin,
        NEXTAUTH_URL=origin,NEXTAUTH_SECRET='synthetic-feedback-web-session',NEXT_PUBLIC_ALLOW_LOOPBACK='1',
        ATOM_PRODUCT_PROFILE='core',NEXT_PUBLIC_ATOM_PRODUCT_PROFILE='core',NEXT_TELEMETRY_DISABLED='1')
    assert not (frontend/'.next').is_symlink()
    log=(tmp_path/'frontend.log').open('w')
    process=subprocess.Popen(['node','node_modules/next/dist/bin/next','dev','--webpack','-H','127.0.0.1','-p',str(port)],cwd=frontend,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    try:
        deadline=time.monotonic()+100
        while time.monotonic()<deadline:
            assert process.poll() is None,'Frontend exited'
            try:
                with urlopen(origin+'/api/health',timeout=3) as response:
                    if response.status==200:break
            except Exception:time.sleep(.5)
        else:pytest.fail('Frontend health unavailable')
        encoded=subprocess.check_output(['node','-e',"require('next-auth/jwt').encode({secret:process.env.NEXTAUTH_SECRET,token:{id:'reviewer',sub:'reviewer',backendToken:'synthetic-session'}}).then(v=>process.stdout.write(v))"],cwd=frontend,env=env,text=True)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            try:
                context=browser.new_context(viewport={'width':1440,'height':1000})
                context.add_cookies([{'name':'next-auth.session-token' if auth_mode=='nextauth' else 'auth_token',
                    'value':encoded if auth_mode=='nextauth' else 'synthetic-session','url':origin,'httpOnly':True}])
                if auth_mode=='legacy_bearer':context.add_init_script("localStorage.setItem('auth_token','synthetic-session')")
                if auth_mode=='nextauth':
                    context.add_init_script("if(sessionStorage.getItem('feedback.initialLegacyAuthAbsent')===null) sessionStorage.setItem('feedback.initialLegacyAuthAbsent',String(!localStorage.getItem('auth_token')&&!localStorage.getItem('token')))")
                page=context.new_page(); writes=[]; lost={}
                page.on('request',lambda r:writes.append(r.url) if r.method=='POST' and ('/api/reasoning/feedback' in r.url or '/chat-feedback/clear' in r.url) else None)
                if surface == 'audit':
                    page.goto(origin+'/agents',wait_until='domcontentloaded',timeout=90000)
                    page.get_by_title('View Reasoning Trace',exact=True).wait_for(timeout=60000)
                    expected_subject = 'Synthetic retained thought' if step_material == 'thought' else {'tool':'synthetic-read','params':{'key':'value','quantity':3.0}}
                    rendered_subject = expected_subject if isinstance(expected_subject,str) else page.evaluate('(value) => JSON.stringify(value)', expected_subject)
                    def open_audit():
                        page.get_by_title('View Reasoning Trace',exact=True).click()
                        page.get_by_role('button',name='Reasoning Process (1 steps)',exact=True).click(timeout=30000)
                        page.get_by_text(rendered_subject,exact=True).wait_for(timeout=15000)
                    open_audit()
                    up=page.get_by_role('button',name='Approve reasoning step 1',exact=True)
                    if delivery=='lost':
                        def lose_audit(route):
                            response=route.fetch();lost['status']=response.status;route.abort('failed')
                        page.route('**/api/reasoning/feedback?*',lose_audit)
                    up.click()
                    if delivery=='lost':
                        check=page.get_by_role('button',name='Check original reasoning feedback',exact=True)
                        check.wait_for(timeout=15000)
                        expect(check).to_be_enabled(timeout=30000)
                        assert lost.get('status')==200,lost
                        page.unroute('**/api/reasoning/feedback?*')
                        page.reload(wait_until='domcontentloaded');open_audit()
                        page.get_by_role('button',name='Check original reasoning feedback',exact=True).click()
                    page.get_by_text('Feedback recorded.',exact=True).wait_for(timeout=20000)
                    with world.Session() as db:
                        row=db.query(AgentFeedback).one()
                        assert json.loads(row.original_output)==expected_subject
                        assert row.agent_execution_id=='own-execution'
                        assert db.get(AgentReasoningStep,'opaque-step-not-agent-run').feedback_score==1
                        assert db.query(AuditLog).filter(AuditLog.action=='agent_feedback_submitted').count()==1
                    assert len(writes)==1,writes
                    page.screenshot(path=str(tmp_path/'agent-audit-confirmed.png'))
                    (tmp_path/'agent-audit-browser.json').write_text(json.dumps({'surface':'real agents page audit','auth_mode':auth_mode,'delivery':delivery,'training_posts':1,'training_receipts':1,'stored_subject':expected_subject,'step_material':step_material,'original_execution_id':'own-execution','original_step_number':4,'model_calls':0,'audit_list_and_source':'real SQL routes','identity_agent_list':'controlled','sdk_initial_without_legacy_token':auth_mode=='nextauth'},indent=2)+'\n')
                else:
                    page.goto(origin+'/canvas/own-canvas?agent_id=own-agent&session=feedback-session',wait_until='domcontentloaded',timeout=90000)
                    page.get_by_text('Synthetic answer',exact=True).wait_for(timeout=60000)
                    up=page.get_by_role('button',name='Thumbs up',exact=True)
                    up.wait_for(timeout=15000)
                    if delivery=='lost':
                        def lose(route):
                            response=route.fetch();lost['status']=response.status;route.abort('failed')
                        page.route('**/api/reasoning/feedback?*',lose)
                    up.click()
                    if delivery=='lost':
                        check=page.get_by_role('button',name='Check original agent feedback',exact=True)
                        check.wait_for(timeout=15000);expect(check).to_be_enabled(timeout=30000);assert lost.get('status')==200,lost
                        page.unroute('**/api/reasoning/feedback?*')
                        page.reload(wait_until='domcontentloaded')
                        check=page.get_by_role('button',name='Check original agent feedback',exact=True)
                        check.wait_for(timeout=45000);check.click()
                    page.wait_for_function("document.querySelector('button[aria-label=\"Thumbs up\"] svg')?.classList.contains('text-green-500')",timeout=20000)
                    page.get_by_role('button',name='Thumbs up',exact=True).click()
                    page.wait_for_function("!document.querySelector('button[aria-label=\"Thumbs up\"] svg')?.classList.contains('text-green-500')",timeout=20000)
                    with world.Session() as db:
                        assert db.query(AgentFeedback).count()==1
                        assert json.loads(db.query(AgentFeedback).one().original_output) == 'Synthetic answer'
                        assert db.query(AuditLog).filter(AuditLog.action=='agent_feedback_submitted').count()==1
                        assert db.query(AuditLog).filter(AuditLog.action=='canvas_chat_feedback_cleared').count()==1
                        assert db.get(CanvasContext,'own-context').current_state['chat_feedback']['Synthetic answer'] is None
                    assert len(writes)==2,writes
                    if auth_mode=='nextauth':assert page.evaluate("sessionStorage.getItem('feedback.initialLegacyAuthAbsent')")=='true'
                    page.screenshot(path=str(tmp_path/'feedback-confirmed.png'))
                    (tmp_path/'feedback-browser.json').write_text(json.dumps({'auth_mode':auth_mode,'delivery':delivery,'training_posts':1,'clear_posts':1,'feedback_rows':1,'visible_training_subject_verified':True,'training_receipts':1,'clear_receipts':1,'sdk_cookie_only_initial_input':auth_mode=='nextauth','existing_legacy_mirror_after_session':bool(page.evaluate("localStorage.getItem('auth_token')")),'model_calls':0,'external_connect_attempts':len(outbound),'document_history_identity_transport':'controlled','feedback_sql_and_gateway':'real'},indent=2)+'\n')
                assert not outbound
            except Exception:
                page.screenshot(path=str(tmp_path/'failure.png'));(tmp_path/'failure.html').write_text(page.content());raise
            finally:browser.close()
    finally:
        if process.poll() is None:
            os.killpg(process.pid,signal.SIGTERM)
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=5)
        log.close();server.should_exit=True;thread.join(timeout=10);backend_socket.close()


@pytest.mark.parametrize('delivery', ['normal', 'lost'])
@pytest.mark.parametrize('step_material', ['thought', 'action'])
def test_actual_agent_audit_feedback(mirrors, tmp_path, monkeypatch, delivery, step_material):
    test_actual_canvas_feedback_and_clear(mirrors, tmp_path, monkeypatch, 'nextauth', delivery, surface='audit', step_material=step_material)
