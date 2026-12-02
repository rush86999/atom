"""Independent scope/material/receipt joins of retained browser and SQL evidence."""
from pathlib import Path
import json,uuid
from urllib.parse import unquote
p=Path(__file__).parent
load=lambda name:json.loads((p/name).read_text())
v=load('VERIFICATION.json');o=load('BROWSER_CAPTURE.json');s=load('SERVED_STATUS.json');f=load('FINAL_READBACK.json')
assert v['executed_source']==o['source']==s['source']=='e2914d7a54ba'
assert v['backend']=={k:{'passed':184,'failed':0,'errors':0,'skipped':0} for k in ['3.11','3.14']}
assert v['jest']=={'passed':165,'suites':9} and v['proxy_passed']==19 and v['typescript_exit']==0
assert o['passed'] and s['browser_passed'] and s['all_owned_processes_terminal'] and s['tracked_runtime_source_unchanged']
assert o['credential_submissions']==1 and o['identity']=={'status':200,'id':'task-browser-owner','workspace_id':'browser-workspace','tenant_id':'browser-tenant','role':'member'}
assert o['initial_source']['source']==o['restarted_source']['source']=='e2914d7a54ba'
assert o['initial_source']['pid']!=o['restarted_source']['pid']
assert f['actor']=={'id':'task-browser-owner','tenant_id':'browser-tenant','workspace_id':'browser-workspace','role':'member','status':'active','is_active':1}
assert {k:f[k] for k in ['tasks','receipts','counts']}==o['final']
for name in ['seed','before_stale_discard','after_stale_discard','after_fresh','after_cancel_loss','after_cancel_recovery','before_committed_discard','final']:
 assert o[name]['counts']=={'users':1,'workspaces':1,'tenants':1,'service_projects':0}
assert [(len(o[k]['tasks']),len(o[k]['receipts'])) for k in ['seed','before_stale_discard','after_stale_discard','after_fresh','after_cancel_loss','after_cancel_recovery','before_committed_discard','final']]==[(1,1),(1,2),(1,3),(2,4),(2,5),(2,5),(3,6),(3,6)]
assert o['before_stale_discard']['tasks']==o['after_stale_discard']['tasks']
assert o['after_cancel_loss']==o['after_cancel_recovery'] and o['before_committed_discard']==o['final']
assert o['stale']['status']==409 and o['stale']['body']['error_code']=='STALE_TARGET' and o['stale']['body']['verification']['effect']=='none'
e=o['requests'];assert len(e)==11
assert e[2]['body']==e[3]['body']['request']
assert e[5]['body']==e[6]['body']['request']==e[7]['body']['request']==e[8]['body']
assert e[9]['body']==e[10]['body']['request']
for i,x in enumerate(e):
 b=x['body'].get('request',x['body'])
 if i==1:continue # Independent same-account peer write deliberately uses ordinary API identity.
 assert (b['expected_actor_id'],b['expected_tenant_id'],b['expected_workspace_id'])==('task-browser-owner','browser-tenant','browser-workspace')
 if 'request' in x['body']:
  assert unquote(x['path']).split('/')[-2]==b['operation_id']
assert len({e[i]['body']['operation_id'] for i in [0,2,4,5,9]})==5
assert [e[i]['body']['kind'] for i in [3,6,7,10]]==['update','create','create','create']
retained=list(o['retained_after_loss'].values());assert len(retained)==1
intent=json.loads(retained[0]);assert intent['operationId']==e[5]['body']['operation_id']
assert intent['scope']=={'actor_id':'task-browser-owner','tenant_id':'browser-tenant','workspace_id':'browser-workspace'}
receipts={r['id']:r for r in f['receipts']};assert len(receipts)==6
seed=e[2]['body']['expected_task']['id'];assert seed==e[3]['body']['task_id']
for i,action in [(0,'task_create'),(4,'task_create'),(9,'task_create')]:
 op=e[i]['body']['operation_id'];target=str(uuid.uuid5(uuid.NAMESPACE_URL,op));r=receipts[op]
 assert r=={'id':op,'action':action,'resource':'task:'+target,'user_id':'task-browser-owner'}
for i,target in [(2,seed),(5,str(uuid.uuid5(uuid.NAMESPACE_URL,e[5]['body']['operation_id'])))]:
 op=e[i]['body']['operation_id'];assert receipts[op]=={'id':op,'action':'task_request_cancelled','resource':'task-request:'+target,'user_id':'task-browser-owner'}
assert receipts[o['peer']['operation_id']]['action']=='task_update'
assert receipts[o['peer']['operation_id']]['resource']=='task:'+seed
assert sorted(t['title'] for t in f['tasks'])==['Already completed original','Fresh chosen task','Peer winner preserved']
for name,http in [('lost_cancellation',200),('late_original',409)]:
 r=o[name];b=r['body'];assert r['status']==http and b['cancelled'] is True and b['original_effect']=='none'
 assert b['operation_id']==b['audit_id']==b['verification']['audit_id']==e[5]['body']['operation_id']
 assert b['verification']['effect']=='committed' and b['verification']['effect_scope']=='request_cancellation'
 assert b['verification']['status'] in ['verified','already_applied']
assert len(o['responses'])==1 and o['responses'][0]['status']==200 and o['responses'][0]['body']['cancelled'] is True
assert o['completed_original']['body']['operation_id']==e[9]['body']['operation_id']
assert receipts[e[9]['body']['operation_id']]['action']=='task_create'
assert o['attempts']=={'create':5,'update':2,'cancel':3,'check':1}
assert load('HARNESS_NEGATIVE.json')['task_requests']==0
print('Passed exact material/scope/receipt/target/count/first-writer/restart cancellation joins')
