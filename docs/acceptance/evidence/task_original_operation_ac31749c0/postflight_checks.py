"""Independent joins of retained actual browser events and selected SQL rows."""
import json
from pathlib import Path
p=Path(__file__).parent
load=lambda name:json.loads((p/name).read_text())
v=load('VERIFICATION.json');events=load('EVENT_TRACE.json');r=load('READBACKS.json')['snapshots'];fresh=load('FINAL_READBACK.json')
assert v['executed_source']=='ac31749c034c' and v['browser']['passed']
assert v['browser']['initial_pid']!=v['browser']['restarted_pid']
assert v['browser']['source_unchanged'] and v['browser']['all_owned_processes_terminal']
assert v['browser']['credential_submissions']==1 and v['browser']['timezone']=='America/Toronto'
assert fresh['actor']=={'id':'task-browser-owner','tenant_id':'browser-tenant','workspace_id':'browser-workspace','role':'member','status':'active','is_active':1}
for snapshot in r.values():assert snapshot['counts']=={'users':1,'workspaces':1,'tenants':1,'service_projects':0}
assert r['after_loss']==r['after_recovery']==r['after_missing_check']
assert r['after_update_loss']==r['after_update_recovery'] and r['after_delete_loss']==r['final']
assert {key:fresh[key] for key in ['tasks','receipts','counts']}==r['final']
e=events['requests'];assert [x['kind'] for x in e]==['create','read_only_check','create','read_only_check','create','update','read_only_check','delete','read_only_check']
assert e[2]['body']==e[4]['body']
for event in e:
 body=event['body']['request'] if event['kind']=='read_only_check' else event['body']
 assert (body['expected_actor_id'],body['expected_tenant_id'],body['expected_workspace_id'])==('task-browser-owner','browser-tenant','browser-workspace')
for write,check in [(e[0],e[1]),(e[2],e[3]),(e[5],e[6]),(e[7],e[8])]:assert write['body']==check['body']['request']
receipts={x['id']:x for x in r['final']['receipts']};assert len(receipts)==4
first=r['after_loss']['tasks'][0]['id'];second=next(t['id'] for t in r['after_explicit_retry']['tasks'] if t['id']!=first)
for event,kind,target in [(e[0],'create',first),(e[4],'create',second),(e[5],'update',first),(e[7],'delete',second)]:
 receipt=receipts[event['body']['operation_id']]
 assert (receipt['action'],receipt['resource'],receipt['user_id'])==('task_'+kind,'task:'+target,'task-browser-owner')
 if kind!='create':assert event['target']==event['body']['expected_task']['id']==target
assert len(r['after_explicit_retry']['tasks'])==2 and len(r['after_explicit_retry']['receipts'])==2
assert len(r['after_update_loss']['tasks'])==2 and len(r['after_update_loss']['receipts'])==3
assert r['final']['tasks']==[{'id':first,'title':'Revised original task','user_id':'task-browser-owner','tenant_id':'browser-tenant','status':'todo'}]
assert [(x['kind'],x['task_id']) for x in events['committed_before_drop']]==[('create',first),('update',first),('delete',second)]
for record in events['committed_before_drop']:assert record['operation_id'] in receipts
upgrade=load('ORIGINAL_RECEIPT_UPGRADE.json');assert upgrade['phase']=='passed' and upgrade['original_database_members_unchanged'] and upgrade['new_target_or_audit_writes']==0
assert upgrade['returned_due_date'].endswith('+00:00')
print('Passed original scope/request/receipt/resource/target/count/UTC/restart and read-only-upgrade joins')
