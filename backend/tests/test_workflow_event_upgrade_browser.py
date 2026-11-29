"""Opt-in browser acceptance: real Next editor/API/worker, seeded session and Graph wire.

Run only with ATOM_EVENT_BROWSER_ACCEPTANCE=1 and an explicitly provisioned
ATOM_WORLD_STORAGE_PATHS. No production account, credential or provider is used.
"""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from urllib.request import urlopen
import pytest
from core.models import User, Notification, WorkflowExecution, TaskOperationRecord
from tests.test_workflow_event_source_http import http_world, save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_upgrade_ownership import ownership_world

pytestmark = pytest.mark.skipif(os.getenv('ATOM_EVENT_BROWSER_ACCEPTANCE') != '1', reason='explicit isolated browser world required')


@pytest.mark.parametrize('ownership_required',[False,True],ids=['bound','unbound-proof'])
def test_real_editor_explicit_legacy_upgrade_and_retained_work(http_world,tmp_path,monkeypatch,request,ownership_required):
    import uvicorn
    from playwright.sync_api import sync_playwright
    from core.world_storage_guard import assert_worlds_root_usable
    from core.workflow_engine import WorkflowEngine
    from core.execution_state_manager import ExecutionStateManager
    from core.workflow_event_worker import process_pending_event_executions_once
    assert_worlds_root_usable(where='workflow event browser acceptance')
    client, factory, provider, principal, adapter = http_world
    from tests.test_workflow_event_source_upgrade_preparation import legacy
    if ownership_required:
        legacy_document=request.getfixturevalue('ownership_world')[4]
    else:
        _,_,_,_,legacy_document,_=legacy(http_world)
    save_rule(client)
    seeded = client.get('/api/v1/workflows/workflows/mail-rule').json()
    for index, node in enumerate(seeded['nodes']):
        node['position'] = {'x': index * 420, 'y': 100}
    arranged = client.put('/api/v1/workflows/workflows/mail-rule', json={
        'revision': seeded['revision'], 'reason': 'Arrange scratch browser fixture', 'nodes': seeded['nodes']})
    assert arranged.status_code == 200, arranged.text
    from urllib.parse import urlsplit
    initial=next(c[2] for c in provider['calls'] if c[0]=='POST')
    callback=urlsplit(initial['notificationUrl'])
    item={'subscriptionId':'provider-subscription','clientState':initial['clientState'],
          'changeType':'created','resourceData':{'id':'message-one'}}
    assert client.post(callback.path+'?'+callback.query,json={'value':[item]}).json()['admitted']==1
    with factory() as db:
        original=db.query(TaskOperationRecord).filter_by(operation_id=legacy_document['operation_id']).one()
        frozen={c.name:getattr(original,c.name) for c in original.__table__.columns}
    previous=adapter.service._make_graph_request.side_effect
    provider['legacy_removed']=False
    async def upgrade_wire(method,url,token,data=None,**options):
        if url.endswith('/subscriptions/provider-subscription'):
            if method=='DELETE':
                provider['calls'].append((method,url,None));provider['legacy_removed']=True
                return {'status':'success','data':None}
            if method=='GET' and provider['legacy_removed']:
                provider['calls'].append((method,url,None));return {'status':'error','code':404}
        if '/messages/immutable-browser-' in url:
            identifier=url.rsplit('/',1)[-1].split('?')[0]
            assert options.get('prefer_immutable_id') is True
            stamp=provider['received_at'] if identifier=='immutable-browser-old' else provider['fresh_received_at']
            return {'status':'success','data':{'id':identifier,'subject':'invoice',
                'body':{'contentType':'text','content':'Synthetic source text'},'receivedDateTime':stamp}}
        result=await previous(method,url,token,data,**options)
        if method=='POST' and url.endswith('/subscriptions'):
            assert options.get('prefer_immutable_id') is True
            result['data']['id']='canonical-browser-subscription';provider['record']['id']='canonical-browser-subscription'
        return result
    adapter.service._make_graph_request.side_effect=upgrade_wire
    app = client.app
    from api.product_profile_routes import router as profile_router
    from core import product_profile
    app.include_router(profile_router)
    monkeypatch.setenv('ATOM_PRODUCT_PROFILE', 'core')
    monkeypatch.setattr(product_profile, '_PROFILE_CACHE', None)
    @app.get('/api/v1/external-integrations/')
    def no_external_bridge_pieces():
        # The native event adapter is under test, not the optional pieces bridge.
        return []
    @app.get('/api/auth/me')
    def synthetic_current_session():
        # Principal transport is controlled, as in the HTTP fixture. Read the
        # same authoritative scratch User row; no live login is claimed.
        with factory() as db:
            actor = db.get(User, 'owner')
            return {key: getattr(actor, key) for key in ('id', 'email', 'role', 'status',
                'tenant_id', 'workspace_id', 'first_name', 'last_name')}
    root = Path(__file__).resolve().parents[2]
    frontend = root / 'frontend-nextjs'
    assert not (frontend / '.next').is_symlink()
    backend_socket = socket.socket(); backend_socket.bind(('127.0.0.1', 0)); backend_socket.listen(128)
    backend_port = backend_socket.getsockname()[1]
    free = socket.socket(); free.bind(('127.0.0.1', 0)); frontend_port = free.getsockname()[1]; free.close()
    origin = f'http://127.0.0.1:{frontend_port}'
    backend = f'http://127.0.0.1:{backend_port}'
    from starlette.middleware.cors import CORSMiddleware
    served_app = CORSMiddleware(app, allow_origins=[origin], allow_credentials=True,
        allow_methods=['*'], allow_headers=['*'])
    server = uvicorn.Server(uvicorn.Config(served_app, log_level='warning', lifespan='off'))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [backend_socket]}, daemon=True)
    thread.start()
    env = {k: os.environ[k] for k in ('PATH', 'HOME', 'TMPDIR') if k in os.environ}
    env.update(NODE_ENV='development', BACKEND_URL=backend, NEXT_PUBLIC_API_URL=backend,
        NEXT_PUBLIC_ALLOW_LOOPBACK='1', NEXTAUTH_URL=origin,
        NEXTAUTH_SECRET='synthetic-isolated-workflow-web-session', ATOM_PRODUCT_PROFILE='core',
        NEXT_PUBLIC_ATOM_PRODUCT_PROFILE='core', NEXT_TELEMETRY_DISABLED='1')
    log = (tmp_path / 'frontend.log').open('w')
    frontend_process = subprocess.Popen(['node', 'node_modules/next/dist/bin/next', 'dev', '--webpack', '-H', '127.0.0.1', '-p', str(frontend_port)],
        cwd=frontend, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    browser = None
    try:
        deadline=time.monotonic()+100
        while time.monotonic()<deadline:
            assert frontend_process.poll() is None,'isolated frontend exited'
            try:
                with urlopen(origin+'/api/health',timeout=3) as response:
                    if response.status==200:break
            except Exception:time.sleep(0.5)
        else:pytest.fail('isolated frontend did not become healthy')
        encoded=subprocess.check_output(['node','-e',
            "require('next-auth/jwt').encode({secret:process.env.NEXTAUTH_SECRET,token:{id:'owner',sub:'owner',backendToken:'synthetic-session'}}).then(v=>process.stdout.write(v))"],cwd=frontend,env=env,text=True)
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(headless=True)
            context=browser.new_context(viewport={'width':1440,'height':1000})
            context.add_cookies([{'name':'next-auth.session-token','value':encoded,'url':origin,'httpOnly':True}])
            context.add_init_script("localStorage.setItem('auth_token','synthetic-session')")
            page=context.new_page()
            page.goto(origin+'/automations',wait_until='domcontentloaded',timeout=90000)
            page.get_by_role('heading',name='Automations is not part of this release',exact=True).wait_for(timeout=30000)
            assert page.get_by_role('button',name='Upgrade event delivery',exact=True).count()==0
            assert page.get_by_role('button',name='Verify connection ownership',exact=True).count()==0
            monkeypatch.setenv('ATOM_PRODUCT_PROFILE','full');monkeypatch.setattr(product_profile,'_PROFILE_CACHE',None)
            page.reload(wait_until='domcontentloaded')
            page.get_by_role('button',name='My Workflows',exact=True).click()
            page.get_by_text('Mail source rule',exact=True).wait_for(timeout=45000)
            page.get_by_role('button',name='Edit workflow',exact=True).first.click()
            page.locator('.react-flow__node[data-id="source-trigger"]').click()
            upgrade=page.get_by_role('button',name='Upgrade event delivery',exact=True)
            if ownership_required:
                verify=page.get_by_role('button',name='Verify connection ownership',exact=True)
                verify.wait_for(timeout=30000)
                assert upgrade.count()==0
                assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1
                assert not any(c[0]=='DELETE' for c in provider['calls'])
                with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/verify-upgrade-ownership')) as proof_response:
                    verify.click()
                assert proof_response.value.status==200,proof_response.value.text()
                assert proof_response.value.request.post_data_json=={'registration_id':legacy_document['operation_id'],'expected_contract_version':0}
                proof=proof_response.value.json()
                assert proof['verification']=={'effect':'committed','status':'verified','native_effect':'none'}
                page.get_by_text('Connection ownership verified. Review the separate upgrade consent before continuing.',exact=True).wait_for(timeout=30000)
                assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1
                assert not any(c[0]=='DELETE' for c in provider['calls'])
                with factory() as db:
                    original=db.query(TaskOperationRecord).filter_by(operation_id=legacy_document['operation_id']).one()
                    assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==frozen
                page.screenshot(path=str(tmp_path/'ownership-verified-before-consent.png'))
            upgrade.wait_for(timeout=30000)
            assert not upgrade.is_enabled()
            assert page.get_by_label('Event connection',exact=True).input_value()=='connection'
            assert page.get_by_label('Event',exact=True).input_value()=='message.created'
            import re
            consent=page.get_by_role('checkbox',name=re.compile('only future events'))
            consent.scroll_into_view_if_needed()
            page.get_by_role('region',name='Connected event source').evaluate(
                "async el => { const pane=el.closest('.animate-in'); if(pane) await Promise.all(pane.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).map(a=>a.finished)); }")
            page.screenshot(path=str(tmp_path/'upgrade-before-consent.png'))
            consent.check()
            with page.expect_response(lambda r:r.request.method=='POST' and '/event-sources/connection/upgrade' in r.url) as sent:
                upgrade.click()
            assert sent.value.status==200,sent.value.text()
            assert sent.value.request.post_data_json=={'registration_id':legacy_document['operation_id'],
                'expected_contract_version':0,'acknowledge_history_gap':True,'history_mode':'from_now'}
            page.get_by_text('Event delivery upgraded. Your existing pending work is retained.',exact=True).wait_for(timeout=30000)
            page.screenshot(path=str(tmp_path/'upgrade-confirmed.png'))
            with factory() as db:
                original=db.query(TaskOperationRecord).filter_by(operation_id=legacy_document['operation_id']).one()
                assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==frozen
            assert client.get('/api/v1/workflows/workflows/mail-rule').json()['revision']==arranged.json()['revision']
            page.reload(wait_until='domcontentloaded')
            page.get_by_role('button',name='My Workflows',exact=True).click()
            page.get_by_text('Mail source rule',exact=True).wait_for(timeout=30000)
            page.get_by_role('button',name='Edit workflow',exact=True).first.click()
            page.locator('.react-flow__node[data-id="source-trigger"]').click()
            page.get_by_text('Event delivery registered',exact=True).wait_for(timeout=15000)
            assert page.get_by_role('button',name='Upgrade event delivery',exact=True).count()==0
            assert page.get_by_label('Event connection',exact=True).input_value()=='connection'
            assert page.get_by_label('Event',exact=True).input_value()=='message.created'
            page.get_by_role('region',name='Connected event source').scroll_into_view_if_needed()
            page.screenshot(path=str(tmp_path/'upgrade-reloaded.png'))
            browser.close();browser=None
        created=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
        callback=urlsplit(created['notificationUrl']);endpoint=callback.path+'?'+callback.query
        old_event={'subscriptionId':'canonical-browser-subscription','clientState':created['clientState'],
            'changeType':'created','resourceData':{'id':'immutable-browser-old'}}
        assert client.post(endpoint,json={'value':[old_event]}).json()['ignored']==1
        from datetime import datetime,timezone
        provider['fresh_received_at']=datetime.now(timezone.utc).isoformat()
        fresh=dict(old_event,resourceData={'id':'immutable-browser-fresh'})
        assert client.post(endpoint,json={'value':[fresh]}).json()['admitted']==1
        async def drain():
            engine=WorkflowEngine();engine.state_manager=ExecutionStateManager()
            assert await process_pending_event_executions_once(engine=engine)==2
            await asyncio.gather(*list(engine._background_tasks))
        asyncio.run(drain())
        with factory() as db:
            assert db.query(WorkflowExecution).count()==2 and all(r.status=='COMPLETED' for r in db.query(WorkflowExecution))
            assert db.query(Notification).count()==2
            assert all((r.user_id,r.workspace_id,r.tenant_id)==('owner','workspace','tenant') for r in db.query(Notification))
        assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
        assert sum(c[0]=='DELETE' for c in provider['calls'])==1
        (tmp_path/'browser-result.json').write_text(json.dumps(dict(source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
            core_refused=True,editor_profile='full',ownership_required=ownership_required,ownership_only_native_effect='none' if ownership_required else 'not_exercised',explicit_consent=True,original_enrollment_preserved=True,
            original_binding_after_reload=True,old_event_ignored=True,executions=2,notifications=2,native_creates=2,native_deletes=1,
            principal_transport='seeded scratch session',provider_transport='controlled Graph wire'),indent=2))
    finally:
        import signal
        if browser is not None:browser.close()
        if frontend_process.poll() is None:
            os.killpg(frontend_process.pid,signal.SIGTERM)
            try:frontend_process.wait(timeout=15)
            except subprocess.TimeoutExpired:os.killpg(frontend_process.pid,signal.SIGKILL);frontend_process.wait(timeout=5)
        log.close();server.should_exit=True;thread.join(timeout=10);backend_socket.close()
