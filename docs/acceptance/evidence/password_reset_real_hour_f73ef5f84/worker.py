from pathlib import Path
import os,sys,json,hashlib,socket,re,time,subprocess
from datetime import datetime,timezone
from types import SimpleNamespace
from urllib.parse import urlparse,parse_qs
base=Path(__file__).parent;root=Path(os.environ['ATOM_EVIDENCE_SOURCE_ROOT']).resolve();phase=sys.argv[1]
os.environ.update(TESTING='1',PYTHONDONTWRITEBYTECODE='1',DATABASE_URL='sqlite:///'+str(base/'startup.db'),SECRET_KEY='synthetic-hour-reset',ATOM_DATA_DIR=str(base/'data'),ATOM_LANCEDB_PATH=str(base/'lance'),LANCEDB_URI=str(base/'lance'),ATOM_OFFICE_DIR=str(base/'office'))
sys.path.insert(0,str(root/'backend'))
connect=socket.socket.connect
def deny(self,address):
 if self.family in (socket.AF_INET,socket.AF_INET6):raise PermissionError('No outbound transport in real-hour auth trial')
 return connect(self,address)
socket.socket.connect=deny
files=['backend/core/auth_endpoints.py','backend/core/auth.py','backend/core/auth_2fa_write_service.py','backend/core/security/auth_rate_limit.py','backend/core/security/rbac.py','backend/core/database.py','backend/core/models.py','backend/core/email_utils.py','backend/api/auth_routes.py','backend/core/lazy_integration_registry.py','backend/accounting/models.py','backend/sales/models.py']
hashes={f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
frozen_source=subprocess.check_output(['git','rev-parse','f73ef5f845f1'],cwd=root,text=True).strip()
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==frozen_source
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from core.database import Base,get_db
from core.models import Tenant,Workspace,User,PasswordResetToken
from core.auth import get_password_hash,verify_password
from core.lazy_integration_registry import load_integration
from api.auth_routes import router as mobile_router
import core.auth_endpoints as auth
engine=create_engine('sqlite:///'+str(base/'world.db'),connect_args={'check_same_thread':False});Session=sessionmaker(bind=engine,expire_on_commit=False)
if phase=='initial':
 assert not (base/'state.private.json').exists()
 Base.metadata.create_all(engine)
 with Session() as db:
  assert db.query(User).count()==0
  db.add(Tenant(id='hour-tenant',name='Synthetic hour trial',subdomain='synthetic-hour-reset',is_active=True));db.add(Workspace(id='hour-workspace',name='Synthetic hour trial',tenant_id='hour-tenant'));db.flush()
  db.add(User(id='hour-user',email='hour-reset@example.com',first_name='Synthetic',last_name='Hour',role='member',status='active',is_active=True,workspace_id='hour-workspace',tenant_id='hour-tenant',hashed_password=get_password_hash('InitialPassword1!')));db.commit()
else:
 state=json.loads((base/'state.private.json').read_text());assert state['source_hashes']==hashes
app=FastAPI();routers=[load_integration('auth',registry='api_routers'),mobile_router]
for router in routers:app.include_router(router)
def db_dep():
 with Session() as db:yield db
app.dependency_overrides[get_db]=db_dep
captured=[]
auth.smtp_delivery_configured=lambda:True
auth.send_smtp_email=lambda *args:captured.append(args) or True
auth.get_config=lambda:SimpleNamespace(server=SimpleNamespace(app_url='http://127.0.0.1:1'))
def issue(client):
 before=datetime.now(timezone.utc);mono=time.monotonic();r=client.post('/api/auth/forgot-password',json={'email':'hour-reset@example.com'});after=datetime.now(timezone.utc);assert r.status_code==200
 assert len(captured)==1
 url=re.search(r'https?://\S+',captured.pop()[2]).group(0);token=parse_qs(urlparse(url).query)['token'][0];assert token not in r.text
 with Session() as db:
  row=db.query(PasswordResetToken).filter(PasswordResetToken.token==hashlib.sha256(token.encode()).hexdigest()).one();expiry=row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at.tzinfo is None else row.expires_at
  assert before.timestamp()+3600<=expiry.timestamp()<=after.timestamp()+3600
  return token,row.id,expiry.isoformat(),before.isoformat(),after.isoformat(),mono
with TestClient(app) as client:
 if phase=='initial':
  token,token_id,expiry,before,after,mono=issue(client);r=client.post('/api/auth/verify-token',json={'token':token});assert r.status_code==200 and r.json()['valid'] is True
  with Session() as db:
   user=db.get(User,'hour-user');assert verify_password('InitialPassword1!',user.hashed_password);fingerprint=hashlib.sha256(user.hashed_password.encode()).hexdigest()
  state={'token':token,'token_id':token_id,'expiry_utc':expiry,'request_before_utc':before,'request_after_utc':after,'issued_monotonic':mono,'original_credential_fingerprint':fingerprint,'source_hashes':hashes,'source':frozen_source}
  fd=os.open(base/'state.private.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'w') as f:json.dump(state,f)
  report={'phase':'issued','pid':os.getpid(),'expiry_utc':expiry,'request_before_utc':before,'request_after_utc':after,'issued_monotonic':mono,'initial_verify_valid':True,'token_hashed_at_rest':True,'source_hashes':hashes,'source':state['source'],'auth':'Canonical registry-loaded auth plus mobile router; scratch SQL get_db override only; SMTP readiness/delivery and app URL doubled; no actual email or external network'}
 elif phase=='near_expiry':
  remaining=(datetime.fromisoformat(state['expiry_utc'])-datetime.now(timezone.utc)).total_seconds();assert 10<remaining<50
  r=client.post('/api/auth/verify-token',json={'token':state['token']});assert r.status_code==200 and r.json()['valid'] is True
  report={'phase':'near_expiry_valid','pid':os.getpid(),'at':datetime.now(timezone.utc).isoformat(),'seconds_before_expiry':remaining,'elapsed_monotonic_seconds':time.monotonic()-state['issued_monotonic'],'verify_valid':True}
 elif phase=='finish':
  elapsed=time.monotonic()-state['issued_monotonic'];now=datetime.now(timezone.utc);assert elapsed>=3600 and now>datetime.fromisoformat(state['expiry_utc'])
  r=client.post('/api/auth/verify-token',json={'token':state['token']});assert r.status_code==200 and r.json()['valid'] is False
  r=client.post('/api/auth/reset-password',json={'token':state['token'],'password':'ExpiredAttempt1!'});assert r.status_code==400
  with Session() as db:
   user=db.get(User,'hour-user');old=db.get(PasswordResetToken,state['token_id']);assert hashlib.sha256(user.hashed_password.encode()).hexdigest()==state['original_credential_fingerprint'] and old.used is False
   assert db.query(User).count()==1 and db.query(PasswordResetToken).count()==1
  token,new_id,*_=issue(client);assert new_id!=state['token_id'];r=client.post('/api/auth/verify-token',json={'token':token});assert r.json()['valid'] is True
  r=client.post('/api/auth/reset-password',json={'token':token,'password':'CorrectedPassword1!'});assert r.status_code==200 and r.json()['verification']['status']=='verified'
  used=client.post('/api/auth/reset-password',json={'token':token,'password':'DuplicateAttempt1!'});assert used.status_code==400
  with Session() as db:
   user=db.get(User,'hour-user');assert verify_password('CorrectedPassword1!',user.hashed_password) and not verify_password('InitialPassword1!',user.hashed_password) and not verify_password('ExpiredAttempt1!',user.hashed_password);assert db.query(User).count()==1 and db.query(PasswordResetToken).count()==2
  report={'phase':'expired_refused_fresh_positive_passed','pid':os.getpid(),'at':now.isoformat(),'elapsed_monotonic_seconds':elapsed,'expired_verify_valid':False,'expired_reset_status':400,'expired_attempt_changed_credential':False,'expired_attempt_consumed_token':False,'fresh_reset_verified':True,'duplicate_fresh_status':400,'user_rows':1,'reset_token_rows':2,'source_hashes':hashes,'scope':'Actual elapsed-time public auth handlers, controlled SMTP and scratch SQL; no browser, live mail, full-main boot, whole-auth or whole-goal claim'}
 else:raise ValueError('unknown phase')
engine.dispose();assert hashes=={f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files};(base/(phase+'.json')).write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({'phase':report['phase'],'pid':report['pid']}))
