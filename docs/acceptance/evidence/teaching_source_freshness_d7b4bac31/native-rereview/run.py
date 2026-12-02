from pathlib import Path
import os,sys,json,hashlib,subprocess,shutil,socket
base=Path(__file__).parent;original=Path('/private/tmp/atom-native-teaching-process-boundary-20261202');root=Path('/private/tmp/atom-project-write-claims-20261202')
assert json.loads((original/'VERIFICATION.json').read_text())['phase']=='passed'
def inventory():return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (original/'world').iterdir() if p.is_file()}
q=subprocess.run(['lsof','-t','+D',str(original/'world')],capture_output=True);assert q.returncode==1 and not q.stdout and not q.stderr,'Source world not verified idle'
before=inventory();assert 'learn.db' in before;(base/'world').mkdir()
for n,h in before.items():shutil.copy2(original/'world'/n,base/'world'/n);assert hashlib.sha256((base/'world'/n).read_bytes()).hexdigest()==h
assert inventory()==before
(base/'SOURCE_COPY.json').write_text(json.dumps({'source':str(original/'world'),'destination':str(base/'world'),'members':before,'source_idle':True,'all_bytes_equal':True},indent=2)+'\n')
for f in ['scope.json','reader_v2.py']:shutil.copy2(original/f,base/f)
os.environ.update(TESTING='1',PYTHONDONTWRITEBYTECODE='1',DATABASE_URL='sqlite:///'+str(base/'startup.db'),SECRET_KEY='synthetic-native-rereview',ATOM_DATA_DIR=str(base/'data'),ATOM_LANCEDB_PATH=str(base/'lance'),LANCEDB_URI=str(base/'lance'))
sys.path.insert(0,str(root/'backend'))
connect=socket.socket.connect
def deny(self,address):
 if self.family in (socket.AF_INET,socket.AF_INET6):raise PermissionError('No outbound transport in controlled native re-review')
 return connect(self,address)
socket.socket.connect=deny
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tests.api.test_conversation_learning_native_chat import World
from core.models import AgentRegistry,ChatMessage
meta=json.loads((base/'scope.json').read_text());engine=create_engine('sqlite:///'+str(base/'world/learn.db'));Session=sessionmaker(bind=engine,expire_on_commit=False)
world=object.__new__(World);world.engine=engine;world.Session=Session;world.agent=meta['agent'];world.ws=meta['workspace']
with Session() as db:
 old=next(e for e in db.get(AgentRegistry,world.agent).configuration['learning']['log'] if e['id']==meta['lesson']);binding=old['details']['conversation_learning'];world.user=binding['source_owner_id'];world.chat=binding['thread_id'];message=db.query(ChatMessage).filter(ChatMessage.conversation_id==world.chat,ChatMessage.role=='user').one();message_id=message.id;excerpt=message.content
from core.student_learning_service import get_agent_lessons
with Session() as db:assert not get_agent_lessons(db,world.agent,query='annual prepay exception',workspace_id=world.ws)
token=world.token(world.user)
with world.client() as client:
 payload={'thread_id':world.chat,'source_kind':'native_chat','agent_id':world.agent,'proposed_lesson':'Do not apply the withdrawn annual-prepay exception.','applies_to':['pricing'],'context':{},'method_status':'not_applicable','authority_message_id':message_id,'authority_excerpt':excerpt}
 r=world.call(client,'post','/api/conversation-learning/candidates',token,json=payload);assert r.status_code==200,r.text;c=r.json()['candidate'];path='/api/conversation-learning/candidates/'+c['candidate_id'];body={'thread_id':world.chat,'source_kind':'native_chat','reviewer':'ignored-client-label','expected_revision':c['revision']}
 r=world.call(client,'post',path+'/confirm',token,json=body);assert r.status_code==200,r.text;c=r.json()['candidate'];r=world.call(client,'post',path+'/promote',token,json={**body,'expected_revision':c['revision'],'expected_digest':c['digest']});assert r.status_code==200,r.text;new=r.json()['lesson_id'];assert new!=meta['lesson']
engine.dispose();meta['old_lesson']=meta['lesson'];meta['lesson']=new;(base/'scope.json').write_text(json.dumps(meta)+'\n')
env={k:os.environ[k] for k in ['HOME','PATH','TMPDIR','LANG','TESTING','PYTHONDONTWRITEBYTECODE','DATABASE_URL','SECRET_KEY','ATOM_DATA_DIR','ATOM_LANCEDB_PATH','LANCEDB_URI'] if k in os.environ}
r=subprocess.run(['/usr/local/bin/python3.11',str(base/'reader_v2.py')],env=env,capture_output=True,text=True,timeout=90);(base/'reader.stdout').write_text(r.stdout);(base/'reader.stderr').write_text(r.stderr);assert r.returncode==0;fresh=json.loads(r.stdout.strip().splitlines()[-1]);assert fresh['rows']['own']['ids']==[new] and fresh['rows']['sibling']['ids']==[new] and fresh['rows']['foreign_workspace']['ids']==[];assert next(e for e in fresh['journal']['learning']['log'] if e['id']==meta['old_lesson'])==old;assert inventory()==before
proof={'phase':'passed','source_copy_verified':True,'original_world_unchanged':True,'old_native_lesson_withheld_before_review':True,'public_current_principal_promoted_corrected_instruction':True,'fresh_process':fresh,'old_entry_preserved':True,'scope':'Verified copy of completed world; real scratch JWT/public routes; new source review then durable fresh-process own/sibling recall. No served browser, live model or whole-task claim'};(base/'VERIFICATION.json').write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps({'phase':'passed','new_lesson':new,'old_entry_preserved':True,'original_unchanged':True,'reader_pid':fresh['pid']}))
