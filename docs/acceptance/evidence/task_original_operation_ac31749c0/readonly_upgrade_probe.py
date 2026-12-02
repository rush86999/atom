from pathlib import Path
import os,json,hashlib,shutil,subprocess,socket
h=Path('/private/tmp/atom-agent-cli/task-original-operation-served-response-20261202');w=Path((h/'WORLD.path').read_text().strip());status=json.loads((h/'STATUS.json').read_text());assert status['all_owned_processes_terminal'] and status['tracked_runtime_source_unchanged']
out=Path(__file__).parent;copy=out/'readonly-copy';copy.mkdir();members=[p for p in [w/'world.db',w/'world.db-wal',w/'world.db-shm'] if p.exists()]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
before={p.name:digest(p) for p in members}
for p in members:shutil.copy2(p,copy/p.name);assert digest(copy/p.name)==before[p.name]
obs=json.loads((w/'browser-observations.private.json').read_text());original=obs['requests'][0]['body']
env=json.loads((w/'launch_env.private.json').read_text());os.environ.clear();os.environ.update(env)
os.environ.update(DATABASE_URL='sqlite:///file:'+str(copy/'world.db')+'?mode=ro&uri=true',ATOM_DATA_DIR=str(out/'aux'),ATOM_LANCEDB_PATH=str(out/'lance'),LANCEDB_URI=str(out/'lance'),ATOM_OFFICE_DIR=str(out/'office'))
_original=socket.socket.connect
def deny(self,address):
 if self.family in (socket.AF_INET,socket.AF_INET6):raise PermissionError('No outbound transport in receipt upgrade probe')
 return _original(self,address)
socket.socket.connect=deny
import sys
root=Path('/private/tmp/atom-project-write-claims-20261202');sys.path.insert(0,str(root/'backend'))
from core.database import SessionLocal
from core.models import UserTask,AuditLog
from core.task_write_service import write_task_operation
from api.nav_stub_routes import _task_payload
from types import SimpleNamespace
with SessionLocal() as db:
 result=write_task_operation(db,actor_user=SimpleNamespace(id='task-browser-owner'),payload=original,kind='create',serialize=_task_payload,read_only=True)
 assert result['status']=='already_applied',result['status']
 task=result['data']['task'];assert task['dueDate'].endswith('+00:00')
 assert db.query(UserTask).count()==db.query(AuditLog).filter(AuditLog.action.in_(["task_create","task_update","task_delete"])).count()==1
 assert result['operation_id']==original['operation_id']
 assert task['id']==obs['first_commit']['task_id']
assert {p.name:digest(p) for p in members}==before,'Original retained database changed'
public={'phase':'passed','original_source':'aef8ec86abca','executed_source':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()[:12],'same_original_operation':True,'same_task_id':True,'receipt_status':result['status'],'returned_due_date':task['dueDate'],'task_rows':1,'task_receipt_rows':1,'byte_verified_copy':True,'original_database_members_unchanged':True,'readonly_copy_uri':True,'new_target_or_audit_writes':0,'scope':'Fresh core process on a verified read-only copy of the actual failed browser database with its original private signing configuration; not a duplicate browser campaign or a rewrite of the negative.'}
(out/'VERIFICATION.json').write_text(json.dumps(public,indent=2)+'\n');print(json.dumps(public))
