from pathlib import Path
import os,sys,json,socket,subprocess,hashlib,shutil
base=Path(__file__).parent;root=Path('/private/tmp/atom-project-write-claims-20261202');assert shutil.disk_usage('/private/tmp').free>10.5*2**30
os.environ.update(TESTING='1',PYTHONDONTWRITEBYTECODE='1',DATABASE_URL='sqlite:///'+str(base/'startup.db'),SECRET_KEY='synthetic-native-process',ATOM_DATA_DIR=str(base/'data'),ATOM_LANCEDB_PATH=str(base/'lance'),LANCEDB_URI=str(base/'lance'))
sys.path.insert(0,str(root/'backend'))
connect=socket.socket.connect
def deny(self,address):
 if self.family in (socket.AF_INET,socket.AF_INET6):raise PermissionError('No outbound transport in controlled teaching proof')
 return connect(self,address)
socket.socket.connect=deny
from tests.api.test_conversation_learning_native_chat import World,_candidate_payload
from core.models import AgentRegistry,ChatMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
files=['backend/core/student_learning_service.py','backend/core/conversation_learning.py'];hashes={f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
worlddir=base/'world';worlddir.mkdir();world=World(worlddir);token=world.token(world.user)
with world.client() as client:
 r=world.call(client,'post','/api/conversation-learning/candidates',token,json=_candidate_payload(world,world.user_msg));assert r.status_code==200
 c=r.json()['candidate'];path='/api/conversation-learning/candidates/'+c['candidate_id'];body={'thread_id':world.chat,'source_kind':'native_chat','reviewer':'ignored-client-label','expected_revision':c['revision']}
 r=world.call(client,'post',path+'/confirm',token,json=body);assert r.status_code==200;c=r.json()['candidate']
 r=world.call(client,'post',path+'/promote',token,json={**body,'expected_revision':c['revision'],'expected_digest':c['digest']});assert r.status_code==200;lesson=r.json()['lesson_id']
sibling='process-sibling'
with world.Session() as db:
 db.add(AgentRegistry(id=sibling,name='Sibling',category='operations',module_path='core.generic_agent',class_name='GenericAgent',user_id=world.user,workspace_id=world.ws,tenant_id=world.tenant,status='supervised',configuration={},enabled=True));db.commit()
meta={'agent':world.agent,'sibling':sibling,'workspace':world.ws,'foreign_workspace':world.foreign_ws,'lesson':lesson};(base/'scope.json').write_text(json.dumps(meta)+'\n');world.engine.dispose()
env={k:os.environ[k] for k in ['HOME','PATH','TMPDIR','LANG','TESTING','PYTHONDONTWRITEBYTECODE','DATABASE_URL','SECRET_KEY','ATOM_DATA_DIR','ATOM_LANCEDB_PATH','LANCEDB_URI'] if k in os.environ}
def read(name):
 r=subprocess.run(['/usr/local/bin/python3.11',str(base/'reader.py')],env=env,capture_output=True,text=True,timeout=90)
 (base/(name+'.stdout')).write_text(r.stdout);(base/(name+'.stderr')).write_text(r.stderr);assert r.returncode==0
 return json.loads(r.stdout.strip().splitlines()[-1])
current=read('current');assert current['pid']!=os.getpid();assert current['rows']['own']['ids']==[lesson] and current['rows']['sibling']['ids']==[lesson] and current['rows']['foreign_workspace']['ids']==[]
engine=create_engine('sqlite:///'+str(worlddir/'learn.db'));Session=sessionmaker(bind=engine)
with Session() as db:db.get(ChatMessage,world.user_msg).content='The previous exception has been withdrawn.';db.commit()
engine.dispose()
stale=read('changed');assert stale['pid'] not in [os.getpid(),current['pid']];assert all(not r['ids'] for r in stale['rows'].values());assert stale['journal']==current['journal'];assert hashes=={f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
result={'phase':'passed','parent_pid':os.getpid(),'source_hashes':hashes,'promotion':'one public native create/confirm/promote, actual scratchJWT/currentSQLprincipal; onlyget_db overridden','current_process':current,'changed_source_process':stale,'no_candidate_get':True,'raw_journal_unchanged':True,'network_calls':0,'scope':'Fresh OS-process durable context/current-source proof; no full agent execution, browser, model quality or whole-task claim'}
(base/'VERIFICATION.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({'phase':'passed','current_pid':current['pid'],'changed_pid':stale['pid'],'current_own_and_sibling':1,'changed_own_and_sibling':0,'journal_unchanged':True}))
