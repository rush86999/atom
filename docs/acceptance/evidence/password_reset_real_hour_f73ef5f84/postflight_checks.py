"""Read-only verification of retained public timing/scope reports."""
from pathlib import Path
from datetime import datetime,timezone
import json
p=Path(__file__).parent
load=lambda name:json.loads((p/name).read_text())
a=load('INITIAL.public.json');n=load('NEAR_EXPIRY.json');f=load('FINISH.public.json');i=load('INDEPENDENT_POSTFLIGHT.public.json');sql=load('SQL_READBACK.json');eq=load('SOURCE_EQUIVALENCE.public.json')
assert a['initial_verify_valid'] and a['token_hashed_at_rest'] and n['verify_valid']
expiry=datetime.fromisoformat(a['expiry_utc']);before=datetime.fromisoformat(a['request_before_utc']);after=datetime.fromisoformat(a['request_after_utc'])
assert before.timestamp()+3600<=expiry.timestamp()<=after.timestamp()+3600
assert 3550<n['elapsed_monotonic_seconds']<3600 and 3600<f['elapsed_monotonic_seconds']<3670
assert 10<(expiry-datetime.fromisoformat(n['at'])).total_seconds()<50
assert 0<(datetime.fromisoformat(f['at'])-expiry).total_seconds()<70
assert len({a['pid'],n['pid'],f['pid']})==3
assert not f['expired_verify_valid'] and f['expired_reset_status']==400 and not f['expired_attempt_changed_credential'] and not f['expired_attempt_consumed_token']
assert f['fresh_reset_verified'] and f['duplicate_fresh_status']==400 and f['user_rows']==1 and f['reset_token_rows']==2
assert a['source_hashes']==f['source_hashes'] and len(a['source_hashes'])==12
assert i['phase']=='qualified_real_hour_boundary' and i['expired_attempt_no_effect'] and i['fresh_positive'] and i['duplicate_refused'] and i['current_account_scope_preserved'] and i['source_unchanged']
assert i['elapsed_seconds']==f['elapsed_monotonic_seconds'] and i['new_api_calls']==0 and i['model_calls']==0
assert eq['whole_tree_equals_tested_head'] and eq['tested_tree']==eq['merge_tree']
assert sql['counts']=={'users':1,'workspaces':1,'tenants':1,'password_reset_tokens':2}
assert sql['users']==[{'id':'hour-user','role':'member','status':'active','is_active':1,'workspace_id':'hour-workspace','tenant_id':'hour-tenant'}]
assert len(sql['tokens'])==2 and all(x['user_id']=='hour-user' and x['tenant_id']=='hour-tenant' and x['used']==1 for x in sql['tokens'])
assert datetime.fromisoformat(sql['tokens'][0]['expires_at']).replace(tzinfo=timezone.utc)==expiry
assert load('SETUP_FAILURE.public.json')['token_issued'] is False
assert 'NOT exact executed bytes' in load('PROVENANCE.json')['worker.py']['transform']
print('Passed actual-hour dual-clock/near-expiry/refusal/fresh-positive/duplicate/process/source/safe-SQL joins; controlled SMTP only, no whole-auth claim.')
