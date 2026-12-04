from pathlib import Path
import os,sys,socket,subprocess,json,sqlite3
world=Path(os.environ['PROJECT_BROWSER_WORLD']);dbfile=world/'world.db';phase=sys.argv[1]
assert world.is_dir() and str(dbfile)==os.environ['DATABASE_URL'].removeprefix('sqlite:///')
if phase=='restart':
 assert dbfile.is_file(),'Original DB missing; never seed a replacement'
 with sqlite3.connect('file:'+str(dbfile)+'?mode=ro',uri=True) as check:
  assert check.execute("select count(*) from users where id='project-browser-owner'").fetchone()[0]==1
  assert check.execute('select count(*) from service_projects').fetchone()[0]==1
else:assert phase=='initial' and not dbfile.exists(),'Never overwrite a retained world'
_original_connect=socket.socket.connect
def deny_network(self,address):
 if self.family in (socket.AF_INET,socket.AF_INET6):raise PermissionError('No outbound transport in this scratch backend')
 return _original_connect(self,address)
socket.socket.connect=deny_network
from core.database import Base,engine,SessionLocal
assert Path(engine.url.database).resolve()==dbfile.resolve(),'Wrong database binding'
from core.models import Tenant,Workspace,User
from core.auth import get_password_hash
from core.auth_endpoints import router as auth_router
from api.workflow_template_routes import router as projects_router
from api.product_profile_routes import router as profile_router
import service_delivery.models
if phase=='initial':
 Base.metadata.create_all(engine)
 with SessionLocal() as db:
  db.add(Tenant(id='browser-tenant',name='Scratch organization',subdomain='project-browser',plan_type='free',edition='personal'));db.flush()
  db.add(Workspace(id='browser-workspace',name='Scratch workspace',tenant_id='browser-tenant'));db.flush()
  db.add(User(id='project-browser-owner',email='project-browser@example.invalid',first_name='Project',last_name='Browser',hashed_password=get_password_hash(os.environ['PROJECT_BROWSER_PASSWORD']),role='team_lead',status='active',is_active=True,tenant_id='browser-tenant',workspace_id='browser-workspace',onboarding_completed=True,onboarding_step='completed'));db.commit()
from api.onboarding_routes import router as onboarding_router
from fastapi import FastAPI
from core.logging_config import install_log_redaction
from fastapi.middleware.cors import CORSMiddleware
app=FastAPI();app.add_middleware(CORSMiddleware,allow_origins=[os.environ['PROJECT_FRONTEND']],allow_credentials=True,allow_methods=['*'],allow_headers=['*']);app.include_router(auth_router);app.include_router(projects_router);app.include_router(profile_router);app.include_router(onboarding_router)
sha=subprocess.check_output(['git','rev-parse','HEAD'],cwd=os.environ['PROJECT_SOURCE_ROOT'],text=True).strip()
@app.get('/_source')
def source():return {'source':sha,'pid':os.getpid(),'database_bound':True,'phase':phase,'auth':'canonical scratch password/JWT/credential verification; no auth dependency override','profile':os.environ['ATOM_PRODUCT_PROFILE']}
if __name__=='__main__':
 import uvicorn
 config=uvicorn.Config(app,host='127.0.0.1',port=int(os.environ['PROJECT_BACKEND_PORT']),log_level='warning',lifespan='off');install_log_redaction();uvicorn.Server(config).run()
