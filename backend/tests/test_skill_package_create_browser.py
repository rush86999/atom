"""Opt-in served Skill Builder: synthetic identity/scan, real gateway, SQL/files.

Server/process isolation adapted from test_agent_feedback_browser.py. No script
execution, model/provider call or live database. Existing admin guard is real.
"""
import json, os, signal, socket, subprocess, threading, time
from pathlib import Path
from types import SimpleNamespace
from urllib.request import urlopen
import pytest
from fastapi import FastAPI, Request, HTTPException
from sqlalchemy.orm import Session
from core.models import User, AuditLog
from tests.test_skill_package_delete_truth import scratch

pytestmark = pytest.mark.skipif(os.getenv('ATOM_SKILL_CREATE_BROWSER') != '1', reason='explicit isolated owned browser world required')

@pytest.mark.parametrize('profile,delivery', [('core','deferred'),('full','normal'),('full','lost')])
def test_actual_skill_creation_and_original_recovery(scratch, tmp_path, monkeypatch, profile, delivery):
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from core.world_storage_guard import assert_worlds_root_usable
    from core.database import get_db
    from core.auth import get_current_user
    from api.admin import skill_routes
    from api import product_profile_routes
    assert_worlds_root_usable(where='skill creation browser')
    from core import product_profile
    monkeypatch.setenv('ATOM_PRODUCT_PROFILE', profile)
    monkeypatch.setattr(product_profile, '_PROFILE_CACHE', None)
    _, _, _, skills_root, engine = scratch
    monkeypatch.setenv('ATOM_SECURITY_ENABLE_LLM_SCAN', 'false')
    monkeypatch.setattr(skill_routes.StaticAnalyzer, '__init__', lambda self: None)
    scans=[]
    monkeypatch.setattr(skill_routes.StaticAnalyzer, 'scan_content', lambda self, content: scans.append(content) or [])
    app=FastAPI()
    def request_db():
        with Session(engine) as db: yield db
    def actor(request: Request):
        if request.headers.get('authorization') != 'Bearer synthetic-session':
            raise HTTPException(401, 'Scratch identity unavailable')
        with Session(engine) as db:
            row=db.get(User, 'u-admin')
            return SimpleNamespace(**{key:getattr(row,key) for key in ('id','email','role','status','is_active','workspace_id','tenant_id','first_name','last_name')})
    app.dependency_overrides[get_db]=request_db
    app.dependency_overrides[get_current_user]=actor
    @app.get('/api/auth/me')
    def me(request: Request):return {**vars(actor(request)), 'onboarding_completed':True}
    app.include_router(skill_routes.router);app.include_router(product_profile_routes.router)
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
        NEXTAUTH_URL=origin,NEXTAUTH_SECRET='synthetic-skill-create-web-session',NEXT_PUBLIC_ALLOW_LOOPBACK='1',
        ATOM_PRODUCT_PROFILE=profile,NEXT_PUBLIC_ATOM_PRODUCT_PROFILE=profile,NEXT_TELEMETRY_DISABLED='1')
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
        encoded=subprocess.check_output(['node','-e',"require('next-auth/jwt').encode({secret:process.env.NEXTAUTH_SECRET,token:{id:'u-admin',sub:'u-admin',backendToken:'synthetic-session'}}).then(v=>process.stdout.write(v))"],cwd=frontend,env=env,text=True)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            try:
                context=browser.new_context(viewport={'width':1440,'height':1100})
                context.add_cookies([{'name':'next-auth.session-token','value':encoded,'url':origin,'httpOnly':True}])
                page=context.new_page(); writes=[]; reads=[]; lost={}
                def record(request):
                    if '/api/admin/skills' in request.url:
                        (writes if request.method=='POST' else reads).append(request.url)
                page.on('request',record)
                page.goto(origin+'/admin/skills/new',wait_until='domcontentloaded',timeout=90000)
                if profile=='core':
                    page.get_by_role('heading',name='Governance is not part of this release',exact=True).wait_for(timeout=60000)
                    assert not writes
                    with Session(engine) as db: assert db.query(AuditLog).count()==0
                    assert not (skills_root/'t-a'/'skills').exists()
                    page.screenshot(path=str(tmp_path/'core-deferred.png'))
                    (tmp_path/'creation-browser.json').write_text(json.dumps({'profile':profile,'delivery':delivery,'creation_posts':0,'receipt_count':0,'model_calls':0,'script_executions':0},indent=2)+'\n')
                    return
                page.get_by_role('heading',name='Skill Builder',exact=True).wait_for(timeout=60000)
                submit=page.get_by_role('button',name='Create Skill Package',exact=True)
                expect(submit).to_be_enabled(timeout=30000)
                name='browser-'+delivery
                page.get_by_placeholder('e.g., data-scraper',exact=True).fill(name)
                page.get_by_placeholder('What does this skill do?',exact=True).fill('Synthetic stored package')
                page.get_by_placeholder('Tell the agent how to use this skill...',exact=True).fill('Use supplied inputs only.')
                if delivery=='lost':
                    def lose(route):
                        response=route.fetch();lost['status']=response.status;route.abort('failed')
                    page.route('**/api/admin/skills?operation_id=*',lose)
                submit.click()
                package=skills_root/'t-a'/'skills'/name
                if delivery=='lost':
                    check=page.get_by_role('button',name='Check original creation',exact=True)
                    expect(check).to_be_enabled(timeout=30000)
                    assert lost.get('status')==200,lost
                    expect(submit).to_be_disabled()
                    retained=page.evaluate("JSON.parse(sessionStorage.getItem('atom.skill-package.create.u-admin'))")
                    assert set(retained)=={'version','actorId','operationId','requestedName'}
                    assert retained['actorId']=='u-admin' and retained['requestedName']==name
                    inode=package.stat().st_ino
                    page.unroute('**/api/admin/skills?operation_id=*')
                    page.reload(wait_until='domcontentloaded')
                    expect(page.get_by_role('button',name='Check original creation',exact=True)).to_be_enabled(timeout=45000)
                    assert len(writes)==1,writes
                    page.get_by_role('button',name='Check original creation',exact=True).click()
                page.get_by_text("Skill '"+name+"' created successfully",exact=True).wait_for(timeout=30000)
                page.get_by_text(name,exact=True).wait_for(timeout=30000)
                assert page.evaluate("sessionStorage.getItem('atom.skill-package.create.u-admin')") is None
                assert len(writes)==1,writes
                assert len(scans)==1,scans
                assert package.is_dir() and (package/'script.py').is_file()
                if delivery=='lost':assert package.stat().st_ino==inode
                with Session(engine) as db:
                    row=db.query(AuditLog).one()
                    assert row.action=='skill_package_created' and row.success
                    assert row.user_id=='u-admin' and row.tenant_id=='t-a' and row.workspace_id=='ws-a'
                    operation=row.id
                # These surfaces have fixed dark backgrounds even in light mode.
                # Measure rendered luminance rather than trusting a class name.
                for locator in [page.get_by_role('heading',name='Skill Builder',exact=True),
                                page.get_by_placeholder('e.g., data-scraper',exact=True),
                                page.get_by_text(name,exact=True),
                                page.get_by_text('Security Check',exact=True),
                                page.get_by_test_id('refresh-skill-packages'),
                                page.get_by_text('manifest',exact=True)]:
                    color=locator.evaluate('(element) => getComputedStyle(element).color')
                    import re
                    values=[float(v)/255 for v in re.findall(r'[0-9.]+',color)[:3]]
                    channels=[v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4 for v in values]
                    luminance=sum(v*w for v,w in zip(channels,(0.2126,0.7152,0.0722)))
                    assert (luminance+0.05)/0.061>=4.5, color  # darkest card RGB27 background
                page.get_by_role('heading',name='Skill Builder',exact=True).scroll_into_view_if_needed()
                page.screenshot(path=str(tmp_path/'creation-confirmed.png'),full_page=True)
                (tmp_path/'creation-browser.json').write_text(json.dumps({'delivery':delivery,'original_operation':operation,
                    'creation_posts':len(writes),'original_recovery_reads':sum('/operations/' in v for v in reads),
                    'scans':len(scans),'receipt_count':1,'generation_preserved':True,'profile':profile,
                    'identity_and_scan':'controlled','page_gateway_sql_files':'real','script_executions':0,'model_calls':0,
                    'external_connect_attempts':len(outbound)},indent=2)+'\n')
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
