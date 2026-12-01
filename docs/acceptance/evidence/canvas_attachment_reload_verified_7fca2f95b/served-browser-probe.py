"""Controlled served Canvas page; real routes/SQL, synthetic identity, no models."""
import contextlib,json,os,signal,socket,subprocess,threading,time
from pathlib import Path
from types import SimpleNamespace
from urllib.request import urlopen
import pytest
from fastapi import FastAPI,Request,HTTPException
from sqlalchemy.orm import Session
from core.models import User,AgentRegistry,AgentCanvasPresence,CanvasContext,AuditLog
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.mark.parametrize('delivery',['normal','lost'])
def test_served_canvas_attachment_and_original_recovery(context_world,tmp_path,monkeypatch,delivery):
 import uvicorn
 from playwright.sync_api import sync_playwright,expect
 from core.world_storage_guard import assert_worlds_root_usable
 from core.database import get_db
 from core.auth import get_current_user
 from api import canvas_routes,agent_routes,agent_maturity_routes,product_profile_routes
 from core import product_profile
 assert_worlds_root_usable(where='owned Canvas attachment browser')
 monkeypatch.setenv('ATOM_PRODUCT_PROFILE','full');monkeypatch.setattr(product_profile,'_PROFILE_CACHE',None)
 _,engine,user_id=context_world
 with Session(engine) as db:
  db.add(AgentRegistry(id='browser-canvas-hire',name='Canvas Browser Hire',category='operations',module_path='test',class_name='Test',tenant_id='t-a',workspace_id='ws-a',status='student'));db.commit()
 @contextlib.contextmanager
 def local_db():
  with Session(engine) as db:yield db
 monkeypatch.setattr('core.database.get_db_session',local_db)
 def request_db():
  with Session(engine) as db:yield db
 def actor(request:Request):
  if request.headers.get('authorization')!='Bearer synthetic-session':raise HTTPException(401,'Scratch identity unavailable')
  with Session(engine) as db:
   row=db.get(User,user_id)
   return SimpleNamespace(**{k:getattr(row,k) for k in ['id','email','role','status','is_active','workspace_id','tenant_id','first_name','last_name']})
 app=FastAPI();app.dependency_overrides[get_db]=request_db;app.dependency_overrides[get_current_user]=actor
 @app.get('/api/auth/me')
 def me(request:Request):return {**vars(actor(request)),'onboarding_completed':True}
 for router in [canvas_routes.router,agent_routes.router,agent_maturity_routes.router,product_profile_routes.router]:app.include_router(router)
 original_connect=socket.socket.connect;outbound=[]
 def local_only(sock,address):
  if isinstance(address,tuple) and address[0] not in ('127.0.0.1','localhost','::1'):
   outbound.append('python');raise AssertionError('External network forbidden')
  return original_connect(sock,address)
 monkeypatch.setattr(socket.socket,'connect',local_only)
 bound=socket.socket();bound.bind(('127.0.0.1',0));bound.listen(128)
 backend=f'http://127.0.0.1:{bound.getsockname()[1]}'
 free=socket.socket();free.bind(('127.0.0.1',0));port=free.getsockname()[1];free.close();origin=f'http://127.0.0.1:{port}'
 server=uvicorn.Server(uvicorn.Config(app,log_level='warning',lifespan='off'));thread=threading.Thread(target=server.run,kwargs={'sockets':[bound]},daemon=True);thread.start()
 root=Path('/Users/rushiparikh/projects/atom/.worktrees/canvas-context-write-authority-20261130');frontend=root/'frontend-nextjs'
 env={k:os.environ[k] for k in ['PATH','HOME','TMPDIR'] if k in os.environ};env.update(NODE_ENV='development',BACKEND_URL=backend,NEXT_PUBLIC_API_URL=origin,NEXTAUTH_URL=origin,NEXTAUTH_SECRET='synthetic-canvas-browser-owned-session',NEXT_PUBLIC_ALLOW_LOOPBACK='1',ATOM_PRODUCT_PROFILE='full',NEXT_PUBLIC_ATOM_PRODUCT_PROFILE='full',NEXT_TELEMETRY_DISABLED='1')
 assert not (frontend/'.next').is_symlink()
 log=(tmp_path/'frontend.log').open('w');process=subprocess.Popen(['node','node_modules/next/dist/bin/next','dev','--webpack','-H','127.0.0.1','-p',str(port)],cwd=frontend,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 try:
  (tmp_path/'owned-processes.json').write_text(json.dumps({'next_pid':process.pid,'next_pgid':os.getpgid(process.pid),'origin':origin,'backend':backend},indent=2)+'\n')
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
    context=browser.new_context(viewport={'width':1440,'height':1100});context.add_cookies([{'name':'next-auth.session-token','value':encoded,'url':origin,'httpOnly':True}]);page=context.new_page()
    page.route('**/*',lambda route:route.continue_() if route.request.url.startswith(origin) else route.abort())
    posts=[];lost={}
    def attachment(route):
     if route.request.method!='POST':return route.continue_()
     posts.append(route.request.post_data_json)
     if delivery=='lost':
      reply=route.fetch();lost['status']=reply.status;lost['body']=reply.json();route.abort('failed')
     else:route.continue_()
    page.route('**/api/canvas/own-canvas/agents',attachment)
    page.goto(origin+'/canvas/own-canvas',wait_until='domcontentloaded');page.get_by_test_id('add-agent-button').click(timeout=60000)
    option=page.get_by_test_id('attach-agent-option-browser-canvas-hire');expect(option).to_be_visible(timeout=30000);option.click()
    if delivery=='lost':
     check=page.get_by_role('button',name='Check original attachment',exact=True);expect(check).to_be_enabled(timeout=30000)
     assert lost.get('status')==200,lost
     retained=page.evaluate("Object.entries(sessionStorage).filter(([k])=>k.startsWith('atom.canvas.')).map(([k,v])=>[k,JSON.parse(v)])")
     (tmp_path/'retained-before-reload.json').write_text(json.dumps(retained,indent=2)+'\n')
     page.screenshot(path=str(tmp_path/'lost-before-reload.png'),full_page=True)
     page.reload(wait_until='domcontentloaded')
     after_reload=page.evaluate("Object.entries(sessionStorage).filter(([k])=>k.startsWith('atom.canvas.')).map(([k,v])=>[k,JSON.parse(v)])")
     (tmp_path/'retained-after-reload.json').write_text(json.dumps(after_reload,indent=2)+'\n')
     assert after_reload==retained
     assert lost['body']['operation_id']==retained[0][1]['operationId']
     try:expect(page.get_by_role('button',name='Check original attachment',exact=True)).to_be_enabled(timeout=30000)
     except Exception:
      page.screenshot(path=str(tmp_path/'lost-reload-recovery-unavailable.png'),full_page=True);(tmp_path/'lost-reload-visible.txt').write_text(page.locator('body').inner_text());raise
     page.get_by_role('button',name='Check original attachment',exact=True).click()
    page.wait_for_function("Object.keys(sessionStorage).filter(k=>k.startsWith('atom.canvas.attachment.')).length===0",timeout=30000)
    expect(page.get_by_test_id('agent-attach-modal')).not_to_be_visible(timeout=30000)
    assert page.evaluate("Object.keys(sessionStorage).filter(k=>k.startsWith('atom.canvas.attachment.'))")==[]
    page.reload(wait_until='domcontentloaded');expect(page.get_by_text('Canvas Browser Hire',exact=True).first).to_be_visible(timeout=30000)
    page.screenshot(path=str(tmp_path/'attachment-confirmed.png'),full_page=True)
    with Session(engine) as db:
     assert db.query(AuditLog).filter(AuditLog.action=='canvas_agent_attached').count()==1
     assert db.get(CanvasContext,'own-context').agent_id=='browser-canvas-hire'
     assert db.query(AgentCanvasPresence).filter(AgentCanvasPresence.canvas_id=='own-canvas',AgentCanvasPresence.agent_id=='browser-canvas-hire').count()==1
    assert len(posts)==1 and not outbound
    (tmp_path/'verification.json').write_text(json.dumps({'delivery':delivery,'posts':len(posts),'outbound':outbound,'reload':True,'scope':'served page/real gateway/routes/SQL; synthetic identity; no model'},indent=2)+'\n')
   except Exception:
    if 'page' in locals():
     try:
      page.screenshot(path=str(tmp_path/'failure.png'),full_page=True)
      (tmp_path/'failure-visible.txt').write_text(page.locator('body').inner_text())
      (tmp_path/'failure-retained.json').write_text(json.dumps(page.evaluate("Object.entries(sessionStorage).filter(([k])=>k.startsWith('atom.canvas.')).map(([k,v])=>[k,JSON.parse(v)])"),indent=2)+'\n')
     except Exception:pass
    raise
   finally:browser.close()
 finally:
  if process.poll() is None:
   os.killpg(process.pid,signal.SIGTERM)
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=10)
  log.close();server.should_exit=True;thread.join(timeout=8)
