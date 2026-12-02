from pathlib import Path
import os,subprocess,json,hashlib,shutil,xml.etree.ElementTree as ET,shlex,yaml
root=Path('/private/tmp/atom-project-write-claims-20261202');out=Path(__file__).parent
source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
assert subprocess.run(['git','diff','--quiet','HEAD','--','backend','frontend-nextjs','.github'],cwd=root).returncode==0
files=['backend/core/models.py','frontend-nextjs/components/shared/TaskManagement.tsx','frontend-nextjs/components/shared/__tests__/TaskManagement.test.tsx','backend/core/task_write_service.py','backend/core/user_task_service.py','backend/core/orm_transaction_ownership.py','backend/core/agent_decision_write_service.py','backend/api/nav_stub_routes.py','backend/tests/test_nav_stub_task_crud.py','backend/tests/api/test_chat_task_durability.py','backend/tests/test_web_projects_durable_boundary.py','.github/workflows/ci.yml','frontend-nextjs/lib/task-write-intent.ts','frontend-nextjs/lib/__tests__/task-write-intent.test.ts','frontend-nextjs/components/TaskManagement.tsx','frontend-nextjs/components/__tests__/TaskManagement.test.tsx','frontend-nextjs/tests/contracts/task-project-public-boundary.cjs','frontend-nextjs/pages/api/v1/tasks/operations/[operation_id]/reconcile.ts']
def snapshot():return {f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
before=snapshot();results={}
selected=['backend/tests/test_nav_stub_task_crud.py','backend/tests/api/test_chat_task_durability.py','backend/tests/test_web_projects_durable_boundary.py','backend/tests/test_ci_backend_lane_contract.py::test_every_existing_backend_command_environment_and_setup_is_preserved','backend/tests/test_ci_backend_lane_contract.py::test_lineage_ownership_is_single_lane','backend/tests/test_ci_backend_lane_contract.py::test_required_backend_check_waits_for_all_lanes_even_on_failure']
for version in ['3.11','3.14']:
 assert shutil.disk_usage('/private/tmp').free>10*2**30
 p=out/version;p.mkdir()
 env={k:os.environ[k] for k in ['HOME','PATH','TMPDIR','LANG'] if k in os.environ}
 env.update(TESTING='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(root/'backend'),DATABASE_URL='sqlite:///'+str(p/'startup.db'),SECRET_KEY='synthetic-task-final',ATOM_DATA_DIR=str(p/'data'),ATOM_LANCEDB_PATH=str(p/'lance'),LANCEDB_URI=str(p/'lance'),ATOM_OFFICE_DIR=str(p/'office'))
 args=['/usr/local/bin/python'+version,'-m','pytest','-c','/dev/null','--noconftest','-p','no:cacheprovider',*selected,'-q','--tb=short','--basetemp',str(p/'worlds'),'--junitxml',str(p/'junit.xml')]
 (out/'STATUS.json').write_text(json.dumps({'phase':'running','source':source,'version':version,'completed':results})+'\n')
 with (p/'pytest.log').open('w') as f:r=subprocess.run(args,cwd=root,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=180)
 counts={'passed':0,'failed':0,'errors':0,'skipped':0}
 if (p/'junit.xml').exists():
  for c in ET.parse(p/'junit.xml').iter('testcase'):
   k='failed' if c.find('failure') is not None else 'errors' if c.find('error') is not None else 'skipped' if c.find('skipped') is not None else 'passed';counts[k]+=1
 results[version]={'exit_code':r.returncode,'counts':counts,'source_unchanged':before==snapshot()};print(json.dumps({version:results[version]}),flush=True)
 if r.returncode:break
if len(results)==2 and all(x['exit_code']==0 for x in results.values()):
 steps=yaml.safe_load((root/'.github/workflows/ci.yml').read_text())['jobs']['frontend-typecheck']['steps']
 command=next(step['run'] for step in steps if step.get('name')=='Tasks and Projects authority and confirmation controls')
 for name,args in [('jest',shlex.split(command.splitlines()[0])),('proxy',shlex.split(command.splitlines()[1])),('typescript',['npx','tsc','--noEmit'])]:
  assert shutil.disk_usage('/private/tmp').free>10*2**30
  (out/'STATUS.json').write_text(json.dumps({'phase':'running','source':source,'stage':name,'completed':results})+'\n')
  with (out/(name+'.log')).open('w') as f:r=subprocess.run(args,cwd=root/'frontend-nextjs',env={**{k:os.environ[k] for k in ['HOME','PATH','TMPDIR','LANG'] if k in os.environ},'TZ':'America/Toronto'},stdout=f,stderr=subprocess.STDOUT,timeout=120)
  results[name]={'exit_code':r.returncode,'source_unchanged':before==snapshot()};print(json.dumps({name:results[name]}),flush=True)
  if r.returncode:break
result={'phase':'complete','source':source,'results':results,'source_hashes':before,'scope':'Mounted API/scratch SQLite with controlled authentication, shared legacy chat and Project regression, browser intent React/MSW and real proxy contracts; no served browser/real-token/PostgreSQL/multi-worker qualification.'}
(out/'STATUS.json').write_text(json.dumps(result,indent=2)+'\n')
assert len(results)==5 and all(x['exit_code']==0 and x['source_unchanged'] for x in results.values()),result
