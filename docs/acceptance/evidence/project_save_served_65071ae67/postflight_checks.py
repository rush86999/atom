from pathlib import Path
import json
p=Path(__file__).parent;v=json.loads((p/'VERIFICATION.json').read_text());e=json.loads((p/'EVENT_TRACE.json').read_text())['requests'];r=json.loads((p/'READBACKS.json').read_text())
assert v['passed'] and v['all_owned_processes_terminal'] and v['runtime_source_unchanged']
assert v['initial_backend_pid']!=v['fresh_backend_pid'] and v['same_source_after_restart']
assert [x['kind'] for x in e]==['save','read_only_check','second_save','read_only_check','second_save']
assert e[0]['body']==e[1]['body']['request'];assert e[2]['body']==e[3]['body']['request']==e[4]['body']
assert r['after_loss']==r['after_recovery']==r['after_missing_check']
a=r['after_loss'];assert len(a['projects'])==len(a['receipts'])==1
assert a['projects'][0]['id']==v['first_operation']['project_id'] and a['receipts'][0]['id']==v['first_operation']['operation_id']
f=r['final'];assert len(f['projects'])==len(f['receipts'])==2
by_op={x['id']:x for x in f['receipts']};projects={x['id']:x for x in f['projects']};scope=v['actual_canonical_scratch_auth']
for entry in e:
 body=entry['body'].get('request',entry['body']);assert body['expected_actor_id']==scope['id'] and body['expected_workspace_id']==scope['workspace_id'] and body['expected_tenant_id']==scope['tenant_id']
for body in [e[0]['body'],e[2]['body']]:
 receipt=by_op[body['operation_id']];project=projects[receipt['resource'].removeprefix('project:')]
 assert receipt['user_id']==scope['id'] and project['workspace_id']==scope['workspace_id'] and project['name']==body['name']
assert f['counts']=={'users':1,'workspaces':1,'tenants':1}
print('All source/scope/operation/resource/target/count/restart joins passed')
