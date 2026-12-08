"""Opt-in browser acceptance: real Next editor/API/worker, seeded session and Graph wire.

Run only with ATOM_EVENT_BROWSER_ACCEPTANCE=1 and an explicitly provisioned
ATOM_WORLD_STORAGE_PATHS. No production account, credential or provider is used.
"""
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from types import SimpleNamespace
from urllib.request import urlopen
import pytest
from core.models import User, Notification, WorkflowExecution
from tests.test_workflow_event_source_http import http_world, save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_multi_domain import _drain, _rule, calendar_source

pytestmark = pytest.mark.skipif(os.getenv('ATOM_EVENT_BROWSER_ACCEPTANCE') != '1', reason='explicit isolated browser world required')


@contextmanager
def _served_frontend(http_world, tmp_path, monkeypatch):
    """Serve the real Next editor and API against the isolated scratch world."""
    import uvicorn
    from api.product_profile_routes import router as profile_router
    from core import product_profile
    from core.world_storage_guard import assert_worlds_root_usable
    from starlette.middleware.cors import CORSMiddleware
    assert_worlds_root_usable(where='workflow event browser acceptance')
    client, factory, _, _, _ = http_world
    app = client.app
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
    try:
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            assert frontend_process.poll() is None, 'isolated frontend exited'
            try:
                with urlopen(origin + '/api/health', timeout=3) as response:
                    if response.status == 200: break
            except Exception: time.sleep(0.5)
        else: pytest.fail('isolated frontend did not become healthy')
        # Use installed NextAuth's own encoder, with the isolated server key.
        encoded = subprocess.check_output(['node', '-e',
            "require('next-auth/jwt').encode({secret:process.env.NEXTAUTH_SECRET,token:{id:'owner',sub:'owner',backendToken:'synthetic-session'}}).then(v=>process.stdout.write(v))"],
            cwd=frontend, env=env, text=True)
        yield SimpleNamespace(origin=origin, encoded=encoded, root=root,
            product_profile=product_profile)
    finally:
        import signal
        if frontend_process.poll() is None:
            os.killpg(frontend_process.pid, signal.SIGTERM)
            try: frontend_process.wait(timeout=15)
            except subprocess.TimeoutExpired: os.killpg(frontend_process.pid, signal.SIGKILL); frontend_process.wait(timeout=5)
        log.close()
        server.should_exit = True; thread.join(timeout=10); backend_socket.close()


def test_real_editor_source_enrollment_save_reopen_and_event_effect(http_world, tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from core.workflow_engine import WorkflowEngine
    from core.execution_state_manager import ExecutionStateManager
    from core.workflow_event_worker import process_pending_event_executions_once
    client, factory, provider, principal, adapter = http_world
    save_rule(client, condition=None)
    seeded = client.get('/api/v1/workflows/workflows/mail-rule').json()
    for index, node in enumerate(seeded['nodes']):
        node['position'] = {'x': index * 420, 'y': 100}
    arranged = client.put('/api/v1/workflows/workflows/mail-rule', json={
        'revision': seeded['revision'], 'reason': 'Arrange scratch browser fixture', 'nodes': seeded['nodes']})
    assert arranged.status_code == 200, arranged.text
    with _served_frontend(http_world, tmp_path, monkeypatch) as served:
        origin = served.origin
        encoded = served.encoded
        root = served.root
        product_profile = served.product_profile
        browser = None
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={'width': 1440, 'height': 1000})
            context.add_cookies([{'name': 'next-auth.session-token', 'value': encoded, 'url': origin, 'httpOnly': True}])
            context.add_init_script("localStorage.setItem('auth_token','synthetic-session')")
            page = context.new_page()
            page.goto(origin + '/automations', wait_until='domcontentloaded', timeout=90000)
            try:
                page.get_by_role('heading', name='Automations is not part of this release', exact=True).wait_for(timeout=30000)
            except Exception:
                page.screenshot(path=str(tmp_path / 'core-page-failure.png'))
                (tmp_path / 'core-page-failure.txt').write_text(page.locator('body').inner_text())
                raise
            page.screenshot(path=str(tmp_path / 'core-scope.png'))
            monkeypatch.setenv('ATOM_PRODUCT_PROFILE', 'full')
            monkeypatch.setattr(product_profile, '_PROFILE_CACHE', None)
            page.reload(wait_until='domcontentloaded')
            page.get_by_role('button', name='My Workflows', exact=True).click()
            try:
                page.get_by_text('Mail source rule', exact=True).wait_for(timeout=45000)
            except Exception:
                page.screenshot(path=str(tmp_path / 'page-failure.png'))
                (tmp_path / 'page-failure.txt').write_text(page.locator('body').inner_text())
                raise
            page.get_by_role('button', name='Edit workflow', exact=True).first.click()
            page.locator('.react-flow__node[data-id="source-trigger"]').click()
            page.get_by_label('Event connection', exact=True).wait_for(timeout=15000)
            page.get_by_label('Event connection', exact=True).select_option('connection')
            page.get_by_label('Event', exact=True).select_option('message.created')
            page.get_by_role('button', name='Connect event delivery', exact=True).click()
            page.get_by_text('Event delivery registered', exact=True).wait_for()
            page.get_by_role('region', name='Connected event source').evaluate(
                "async el => { const pane = el.closest('.animate-in'); if (pane) await Promise.all(pane.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished)); }")
            page.screenshot(path=str(tmp_path / 'source-enrolled.png'))
            page.get_by_role('button', name='Save Step', exact=True).click()
            page.get_by_role('button', name='Add connection condition', exact=True).click(timeout=8000)
            page.get_by_label('Connection condition', exact=True).fill("${input.event.payload.subject} == 'invoice'")
            page.get_by_role('button', name='Apply connection condition', exact=True).click()
            with page.expect_response(lambda r: r.request.method == 'PUT' and '/workflows/mail-rule' in r.url) as saved:
                page.get_by_role('button', name='Save', exact=True).click()
            assert saved.value.status == 200
            persisted = client.get('/api/v1/workflows/workflows/mail-rule').json()
            assert persisted['event_subscriptions'][0]['event_type'] == 'message.created'
            assert persisted['connections'][0]['condition'] == "${input.event.payload.subject} == 'invoice'"
            page.reload(wait_until='domcontentloaded')
            page.get_by_role('button', name='My Workflows', exact=True).click()
            page.get_by_text('Mail source rule', exact=True).wait_for(timeout=30000)
            page.get_by_role('button', name='Edit workflow', exact=True).first.click()
            page.locator('.react-flow__node[data-id="source-trigger"]').click()
            assert page.get_by_label('Event connection', exact=True).input_value() == 'connection'
            assert page.get_by_label('Event', exact=True).input_value() == 'message.created'
            page.get_by_role('button', name="Edit condition: ${input.event.payload.subject} == 'invoice'", exact=True).click()
            assert page.get_by_label('Connection condition', exact=True).input_value() == "${input.event.payload.subject} == 'invoice'"
            page.get_by_label('Connection condition', exact=True).fill('false')
            page.get_by_role('button', name='Cancel connection condition', exact=True).click()
            edit_condition = page.get_by_role('button', name="Edit condition: ${input.event.payload.subject} == 'invoice'", exact=True)
            edit_condition.click()
            page.get_by_role('button', name='Clear connection condition', exact=True).click()
            page.get_by_role('button', name='Add connection condition', exact=True).wait_for()
            page.get_by_title('Undo (Ctrl+Z)', exact=True).click()
            edit_condition.wait_for()
            page.get_by_text('Event delivery registered', exact=True).wait_for()
            page.get_by_role('region', name='Connected event source').evaluate(
                "async el => { const pane = el.closest('.animate-in'); if (pane) await Promise.all(pane.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished)); }")
            page.screenshot(path=str(tmp_path / 'source-reopened.png'))
            # Current status/refresh successor, using the mounted real API and
            # the same controlled provider/authoritative scratch owner.
            from urllib.parse import urlsplit
            from tests.test_workflow_event_source_lifecycle import report
            from core.workflow_event_source_catchup import catchup_source_once
            from core import workflow_event_source_registration as registry
            from core.models import TenantSetting
            created = next(call[2] for call in provider['calls'] if call[0] == 'POST')
            callback = urlsplit(created['notificationUrl'])
            content = {'subscriptionId': 'provider-subscription', 'clientState': created['clientState'],
                'changeType': 'created', 'resourceData': {'id': 'message-one'}}
            assert client.post(callback.path + '?' + callback.query,
                json={'value': [report(provider, content, 'missed')]}).status_code == 202
            before = len(provider['calls'])
            page.get_by_role('button', name='Refresh source status', exact=True).click()
            page.get_by_text('Missed events are waiting for recovery.', exact=True).wait_for()
            assert len(provider['calls']) == before
            page.screenshot(path=str(tmp_path / 'recovery-pending.png'))
            wire = adapter.service._make_graph_request.side_effect
            async def reset_wire(method, url, token, data=None, **options):
                if '/messages/delta' in url:
                    provider['calls'].append((method, url, None))
                    if not provider.get('recovery_rescan'):
                        return {'status': 'error', 'code': 410}
                    return {'status':'success','data':{'value':[{'id':'message-one',
                        'createdDateTime':'2020-01-01T00:00:00Z'}],
                        '@odata.deltaLink':'https://graph.microsoft.com/v1.0/users/mailbox-one/mailFolders/inbox-one/messages/delta?$deltatoken=controlled-recovered'}}
                return await wire(method, url, token, data, **options)
            adapter.service._make_graph_request.side_effect = reset_wire
            with factory() as db:
                source = db.query(TenantSetting).filter(TenantSetting.setting_key == registry._key('connection', 'outlook')).one()
                current = registry._read_document(source)
            from functools import partial
            assert client.portal is not None
            recovered = client.portal.call(partial(catchup_source_once, 'connection', current['operation_id'], adapter, db_factory=factory))
            assert recovered['status'] == 'reset_required'
            before = len(provider['calls'])
            page.get_by_role('button', name='Refresh source status', exact=True).click()
            page.get_by_text('Event history needs review before recovery can continue.', exact=True).wait_for()
            assert len(provider['calls']) == before
            assert page.get_by_role('button', name='Connect event delivery', exact=True).count() == 0
            page.screenshot(path=str(tmp_path / 'recovery-review.png'))
            page.reload(wait_until='domcontentloaded')
            page.get_by_role('button', name='My Workflows', exact=True).click()
            page.get_by_role('button', name='Edit workflow', exact=True).first.click()
            page.locator('.react-flow__node[data-id="source-trigger"]').click()
            page.get_by_text('Event history needs review before recovery can continue.', exact=True).wait_for()
            assert page.get_by_label('Event connection', exact=True).input_value() == 'connection'
            assert page.get_by_label('Event', exact=True).input_value() == 'message.created'
            page.get_by_role('region', name='Connected event source').evaluate(
                "async el => { const pane = el.closest('.animate-in'); if (pane) await Promise.all(pane.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished)); }")
            page.screenshot(path=str(tmp_path / 'recovery-reopened.png'))
            restart = page.get_by_role('button', name='Restart event recovery', exact=True)
            assert not restart.is_enabled()
            page.get_by_role('checkbox', name='I understand that unavailable event history may be missing.', exact=True).check()
            before = len(provider['calls'])
            restart.click()
            page.get_by_text('Recovery checks available events only. Unavailable history may be missing.', exact=True).wait_for()
            assert len(provider['calls']) == before, 'owner recovery action performed provider I/O'
            assert page.get_by_role('button', name='Restart event recovery', exact=True).count() == 0
            provider['recovery_rescan'] = True
            assert client.portal.call(partial(catchup_source_once, 'connection', current['operation_id'], adapter,
                db_factory=factory))['status'] == 'caught_up'
            page.get_by_role('button', name='Refresh source status', exact=True).click()
            page.get_by_text('The latest event recovery check is complete.', exact=True).wait_for()
            # A later legitimate source write must preserve both cursor proof
            # and the original owner acknowledgement through real lease renewal.
            assert client.post(callback.path + '?' + callback.query,
                json={'value':[report(provider,content,'reauthorizationRequired')]}).status_code == 202
            page.get_by_role('button', name='Refresh source status', exact=True).click()
            page.get_by_text('Event delivery renewal is waiting for confirmation.', exact=True).wait_for()
            page.get_by_text('The latest event recovery check is complete.', exact=True).wait_for()
            from core.workflow_event_source_renewal import renew_source
            assert client.portal.call(partial(renew_source,'connection',current['operation_id'],adapter,
                db_factory=factory))['status'] == 'renewed'
            page.get_by_role('button', name='Refresh source status', exact=True).click()
            page.get_by_text('Event delivery registered', exact=True).wait_for()
            page.get_by_text('The latest event recovery check is complete.', exact=True).wait_for()
            previous_wire=adapter.service._make_graph_request.side_effect
            async def replacement_wire(method,url,token,data=None,**options):
                if method=='GET' and url.endswith('/subscriptions/provider-subscription'):
                    provider['calls'].append((method,url,None))
                    return {'status':'error','code':404}
                response=await previous_wire(method,url,token,data,**options)
                if method=='POST':
                    response['data']['id']='browser-successor'
                    provider['record']['id']='browser-successor'
                return response
            adapter.service._make_graph_request.side_effect=replacement_wire
            assert client.post(callback.path+'?'+callback.query,
                json={'value':[report(provider,content,'subscriptionRemoved')]}).status_code==202
            page.get_by_role('button',name='Refresh source status',exact=True).click()
            restore=page.get_by_role('button',name='Restore event delivery',exact=True)
            restore.wait_for();assert not restore.is_enabled()
            page.get_by_role('checkbox',name='I understand that unavailable event history may be missing.',exact=True).check()
            from core import outbound_operation_claim as operations
            from core.connection_service import ConnectionService
            from core.models import UserConnection,TaskOperationRecord
            mark=operations.mark_status
            def lose_dispatch(record_id,status,**kwargs):
                return False if status==operations.DISPATCHING else mark(record_id,status,**kwargs)
            with monkeypatch.context() as dispatch_patch:
                dispatch_patch.setattr(operations,'mark_status',lose_dispatch)
                restore.click()
                page.get_by_text('Delivery restoration could not be confirmed. Refresh source status before continuing. Do not repeat setup.',exact=True).wait_for()
            from core.workflow_event_source_registration import read_delivery_registration
            pending=read_delivery_registration('connection',current['operation_id'],db_factory=factory)
            abandoned=pending['pending_transport']['intent']['operation_id']
            with factory() as db:
                assert db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==abandoned).one().status==operations.CLAIMED
                db.get(UserConnection,'connection').credentials=ConnectionService()._encrypt({'access_token':'synthetic-browser-reconnected'})
                db.commit()
            provider['expected_token']='synthetic-browser-reconnected'
            assert sum(call[0]=='POST' for call in provider['calls'])==1
            page.get_by_role('button',name='Refresh source status',exact=True).click()
            page.get_by_text('Event delivery restoration is ready to continue. Review and acknowledge the history gap.',exact=True).wait_for()
            restore=page.get_by_role('button',name='Restore event delivery',exact=True)
            assert not restore.is_enabled()
            # The original owner acknowledgement is durable. Returning relevant
            # credentials trigger the real existing maintenance callable, without
            # a second owner POST or a counter callback standing in for work.
            from core.workflow_event_worker import maintain_source_leases_once
            visit=client.portal.call(partial(maintain_source_leases_once,db_factory=factory,
                adapter_factory=lambda source:adapter))
            assert visit=={'scanned':1,'attempted':1,'after_id':None}
            page.get_by_role('button',name='Refresh source status',exact=True).click()
            page.get_by_text('Event delivery registered',exact=True).wait_for()
            restored=read_delivery_registration('connection',current['operation_id'],db_factory=factory)
            assert restored['current_transport']['intent']['supersedes']['operation_id']==abandoned
            with factory() as db:
                assert db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==abandoned).one().status==operations.FAILED_BEFORE_EFFECT
            assert page.get_by_role('button',name='Restore event delivery',exact=True).count()==0
            assert sum(call[0]=='POST' for call in provider['calls'])==2
            assert client.portal.call(partial(catchup_source_once,'connection',current['operation_id'],adapter,
                db_factory=factory))['status']=='caught_up'
            page.get_by_role('button',name='Refresh source status',exact=True).click()
            page.get_by_text('The latest event recovery check is complete.',exact=True).wait_for()
            page.reload(wait_until='domcontentloaded')
            page.get_by_role('button', name='My Workflows', exact=True).click()
            page.get_by_role('button', name='Edit workflow', exact=True).first.click()
            page.locator('.react-flow__node[data-id="source-trigger"]').click()
            page.get_by_text('The latest event recovery check is complete.', exact=True).wait_for()
            page.get_by_text('Recovery checks available events only. Unavailable history may be missing.', exact=True).wait_for()
            page.get_by_role('region', name='Connected event source').evaluate(
                "async el => { const pane = el.closest('.animate-in'); if (pane) await Promise.all(pane.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished)); }")
            page.screenshot(path=str(tmp_path / 'transport-restored-reopened.png'))
            assert sum(call[0] == 'POST' for call in provider['calls']) == 2
            panel = page.get_by_role('region', name='Connected event source').bounding_box()
            assert panel is not None and panel['x'] >= 0 and panel['x'] + panel['width'] <= 1441, panel
            from urllib.parse import urlsplit
            created = [call[2] for call in provider['calls'] if call[0] == 'POST'][-1]
            callback = urlsplit(created['notificationUrl'])
            event = {'subscriptionId': 'browser-successor', 'clientState': created['clientState'],
                'changeType': 'created', 'resourceData': {'id': 'message-one'}}
            assert client.post(callback.path + '?' + callback.query, json={'value': [event]}).status_code == 200
            async def drain():
                engine = WorkflowEngine(); engine.state_manager = ExecutionStateManager()
                assert await process_pending_event_executions_once(engine=engine) == 1
                await asyncio.gather(*list(engine._background_tasks))
            client.portal.call(drain)
            with factory() as db:
                notification = db.query(Notification).one()
                assert notification.user_id == 'owner' and notification.message == 'invoice'
                assert db.query(WorkflowExecution).one().status == 'COMPLETED'
            assert sum(call[0] == 'POST' for call in provider['calls']) == 2
            page.get_by_title('Add step here', exact=True).click()
            page.get_by_test_id('piece-search').fill('Outlook')
            page.get_by_role('button', name='Outlook', exact=True).click()
            page.get_by_role('button', name='Create Event Create a calendar event', exact=True).click()
            with page.expect_response(lambda r: r.request.method == 'PUT' and '/workflows/mail-rule' in r.url) as split_save:
                page.get_by_role('button', name='Save', exact=True).click()
            assert split_save.value.status == 200
            split = client.get('/api/v1/workflows/workflows/mail-rule').json()
            upstream, = [edge for edge in split['connections'] if edge['source'] == 'source-trigger']
            downstream, = [edge for edge in split['connections'] if edge['target'] == 'notify']
            assert upstream['target'] == downstream['source']
            assert upstream['condition'] == "${input.event.payload.subject} == 'invoice'"
            assert not downstream.get('condition')
            browser.close(); browser = None
        (tmp_path / 'browser-result.json').write_text(json.dumps({'source': subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
            'browser_save_reopen': True, 'browser_condition_edit': True, 'condition_preserved_on_split': True, 'owner_recovery_requested': True, 'history_gap_after_reload': True, 'transport_restored': True, 'never_dispatched_replanned': True, 'maintenance_resumed_without_second_owner_post': True, 'reconnection': 'scratch credential update for same native account', 'provider_creates': 2, 'notifications': 1,
            'settled_panel_bounds': panel, 'viewport_width': 1440, 'core_refused': True, 'editor_profile': 'full',
            'principal_transport': 'seeded scratch session', 'provider_transport': 'controlled Graph wire'}))


def test_calendar_source_browser_save_reload_and_one_durable_effect(http_world, calendar_source, tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from urllib.parse import urlsplit
    client, factory, provider, principal, adapter = http_world
    assert calendar_source.service is adapter.service
    _rule(client, 'calendar-rule', 'calendar.event.created', 'Calendar rule ran',
          name='Calendar source rule')
    seeded = client.get('/api/v1/workflows/workflows/calendar-rule').json()
    for index, node in enumerate(seeded['nodes']):
        node['position'] = {'x': index * 420, 'y': 100}
    arranged = client.put('/api/v1/workflows/workflows/calendar-rule', json={
        'revision': seeded['revision'], 'reason': 'Arrange scratch browser fixture',
        'nodes': seeded['nodes']})
    assert arranged.status_code == 200, arranged.text
    with _served_frontend(http_world, tmp_path, monkeypatch) as served:
        origin = served.origin
        encoded = served.encoded
        product_profile = served.product_profile
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport={'width': 1440, 'height': 1000})
            context.add_cookies([{'name': 'next-auth.session-token', 'value': encoded,
                                  'url': origin, 'httpOnly': True}])
            context.add_init_script("localStorage.setItem('auth_token','synthetic-session')")
            page = context.new_page()
            page.goto(origin + '/automations', wait_until='domcontentloaded', timeout=90000)
            try:
                page.get_by_role('heading', name='Automations is not part of this release',
                                 exact=True).wait_for(timeout=30000)
            except Exception:
                page.screenshot(path=str(tmp_path / 'calendar-core-page-failure.png'))
                (tmp_path / 'calendar-core-page-failure.txt').write_text(
                    page.locator('body').inner_text())
                raise
            monkeypatch.setenv('ATOM_PRODUCT_PROFILE', 'full')
            monkeypatch.setattr(product_profile, '_PROFILE_CACHE', None)
            page.reload(wait_until='domcontentloaded')
            page.get_by_role('button', name='My Workflows', exact=True).click()
            try:
                page.get_by_text('Calendar source rule', exact=True).wait_for(timeout=45000)
            except Exception:
                page.screenshot(path=str(tmp_path / 'calendar-page-failure.png'))
                (tmp_path / 'calendar-page-failure.txt').write_text(
                    page.locator('body').inner_text())
                raise
            page.get_by_role('button', name='Edit workflow', exact=True).first.click()
            page.locator('.react-flow__node[data-id="source-trigger"]').click()
            page.get_by_label('Event connection', exact=True).wait_for(timeout=15000)
            page.get_by_label('Event connection', exact=True).select_option('connection')
            page.get_by_label('Event', exact=True).select_option('calendar.event.created')
            page.get_by_role('button', name='Connect event delivery', exact=True).click()
            page.get_by_text('Event delivery registered', exact=True).wait_for()
            page.get_by_role('region', name='Connected event source').evaluate(
                "async el => { const pane = el.closest('.animate-in'); if (pane) await Promise.all(pane.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished)); }")
            page.get_by_role('button', name='Save Step', exact=True).click()
            with page.expect_response(
                    lambda r: r.request.method == 'PUT' and '/workflows/calendar-rule' in r.url) as saved:
                page.get_by_role('button', name='Save', exact=True).click()
            assert saved.value.status == 200
            persisted = client.get('/api/v1/workflows/workflows/calendar-rule').json()
            assert persisted['event_subscriptions'][0]['event_type'] == 'calendar.event.created'
            page.reload(wait_until='domcontentloaded')
            page.get_by_role('button', name='My Workflows', exact=True).click()
            page.get_by_text('Calendar source rule', exact=True).wait_for(timeout=30000)
            page.get_by_role('button', name='Edit workflow', exact=True).first.click()
            page.locator('.react-flow__node[data-id="source-trigger"]').click()
            assert page.get_by_label('Event connection', exact=True).input_value() == 'connection'
            assert page.get_by_label('Event', exact=True).input_value() == 'calendar.event.created'
            page.get_by_text('Event delivery registered', exact=True).wait_for()
            page.get_by_role('region', name='Connected event source').evaluate(
                "async el => { const pane = el.closest('.animate-in'); if (pane) await Promise.all(pane.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished)); }")
            page.screenshot(path=str(tmp_path / 'calendar-source-reopened.png'))
            browser.close()
        created = next(call[2] for call in provider['calls']
                       if call[0] == 'POST' and call[2]['resource'].endswith('/events'))
        callback = urlsplit(created['notificationUrl'])
        item = {'subscriptionId': 'calendar-subscription',
                'clientState': created['clientState'], 'changeType': 'created',
                'resourceData': {'id': 'event-one',
                                 '@odata.type': '#microsoft.graph.event'}}
        principal['signed_in'] = False
        first = client.post(callback.path + '?' + callback.query, json={'value': [item]})
        assert first.status_code == 200 and first.json()['admitted'] == 1, first.text
        _drain(factory)
        with factory() as db:
            execution = db.query(WorkflowExecution).one()
            assert execution.workflow_id == 'calendar-rule'
            assert execution.status == 'COMPLETED', execution.error
            notification = db.query(Notification).one()
            assert notification.title == 'Calendar rule ran'
            assert notification.message == 'Synthetic calendar invoice'
        replay = client.post(callback.path + '?' + callback.query, json={'value': [item]})
        assert replay.status_code == 200, replay.text
        assert replay.json()['admitted'] == 0 and replay.json()['duplicates'] == 1
        _drain(factory)
        with factory() as db:
            assert db.query(WorkflowExecution).count() == 1
            assert db.query(Notification).count() == 1
        assert sum(call[0] == 'POST' for call in provider['calls']) == 1
