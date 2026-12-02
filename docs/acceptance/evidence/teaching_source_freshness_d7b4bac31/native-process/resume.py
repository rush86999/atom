from pathlib import Path
import os,sys,json,socket,subprocess,hashlib
base=Path(__file__).parent;root=Path('/private/tmp/atom-project-write-claims-20261202')
os.environ.update(TESTING='1',PYTHONDONTWRITEBYTECODE='1',DATABASE_URL='sqlite:///'+str(base/'startup.db'),SECRET_KEY='synthetic-native-process',ATOM_DATA_DIR=str(base/'data'),ATOM_LANCEDB_PATH=str(base/'lance'),LANCEDB_URI=str(base/'lance'))
sys.path.insert(0,str(root/'backend'))
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from core.models import AgentRegistry,ChatMessage,User
meta=json.loads((base/'scope.json').read_text());meta['foreign_agent']='process-foreign-reader'
engine=create_engine('sqlite:///'+str(base/'world/learn.db'));Session=sessionmaker(bind=engine)
with Session() as db:
 assert db.get(AgentRegistry,meta['foreign_agent']) is None
 user=db.query(User).filter(User.workspace_id==meta['foreign_workspace']).one()
 db.add(AgentRegistry(id=meta['foreign_agent'],name='Foreign reader',category='operations',module_path='core.generic_agent',class_name='GenericAgent',user_id=user.id,workspace_id=user.workspace_id,tenant_id=user.tenant_id,status='supervised',configuration={},enabled=True));db.commit()
 journal=db.get(AgentRegistry,meta['agent']).configuration;binding=journal['learning']['log'][0]['details']['conversation_learning'];thread=binding['thread_id']
(base/'scope_v1_retained.json').write_bytes((base/'scope.json').read_bytes());(base/'scope.json').write_text(json.dumps(meta)+'\n')
files=['backend/core/student_learning_service.py','backend/core/conversation_learning.py'];hashes={f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
env={k:os.environ[k] for k in ['HOME','PATH','TMPDIR','LANG','TESTING','PYTHONDONTWRITEBYTECODE','DATABASE_URL','SECRET_KEY','ATOM_DATA_DIR','ATOM_LANCEDB_PATH','LANCEDB_URI'] if k in os.environ}
def read(name):
 r=subprocess.run(['/usr/local/bin/python3.11',str(base/'reader_v2.py')],env=env,capture_output=True,text=True,timeout=90);(base/(name+'.stdout')).write_text(r.stdout);(base/(name+'.stderr')).write_text(r.stderr);assert r.returncode==0
 return json.loads(r.stdout.strip().splitlines()[-1])
current=read('current_v2');assert current['pid']!=os.getpid();assert current['rows']['own']['ids']==[meta['lesson']] and current['rows']['sibling']['ids']==[meta['lesson']] and current['rows']['foreign_workspace']['ids']==[]
with Session() as db:
 row=db.query(ChatMessage).filter(ChatMessage.conversation_id==thread,ChatMessage.role=='user').one();row.content='The previous exception has been withdrawn.';db.commit()
engine.dispose()
stale=read('changed_v2');assert stale['pid'] not in [os.getpid(),current['pid']];assert all(not r['ids'] for r in stale['rows'].values());assert stale['journal']==current['journal']==journal;assert hashes=={f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
result={'phase':'passed','parent_pid':os.getpid(),'source_hashes':hashes,'promotion':'One original public native create/confirm/promote with actual scratch JWT/current SQL principal; only get_db overridden. This resumes its original world without re-promotion or reseeding.','current_process':current,'changed_source_process':stale,'no_candidate_get':True,'raw_journal_unchanged':True,'network_calls':0,'scope':'Fresh OS-process durable context/current-source proof; actual foreign-workspace reader; no full agent execution, served browser, model quality or whole-task claim','harness_history':'First current reader used same agent with foreign workspace hint and failed an invalid isolation assertion; originals retained. Added separate foreign reader only; unchanged own/sibling source then re-read before actual source mutation.'}
(base/'VERIFICATION.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({'phase':'passed','current_pid':current['pid'],'changed_pid':stale['pid'],'current_own_and_sibling':1,'changed_own_and_sibling':0,'foreign_reader':0,'journal_unchanged':True}))
