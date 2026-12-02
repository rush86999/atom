from pathlib import Path
import os,subprocess,json,hashlib,xml.etree.ElementTree as ET,shutil
root=Path('/private/tmp/atom-project-write-claims-20261202');run=Path(__file__).parent
source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
assert subprocess.run(['git','diff','--quiet','HEAD','--','backend','.github'],cwd=root).returncode==0
files=['backend/api/nav_stub_routes.py','backend/core/project_write_service.py','backend/core/agent_graduation_service.py','backend/core/constitutional_validator.py','backend/tests/test_graduation_recorded_validation_contract.py','backend/tests/unit/test_constitutional_validator.py','backend/tests/fixtures/ci_backend_additions.json','backend/tests/fixtures/ci_backend_core_extra.json','backend/tests/fixtures/ci_backend_layout_v2.json','backend/core/agent_decision_write_service.py','backend/core/user_task_service.py','backend/tests/test_web_projects_durable_boundary.py','backend/tests/test_nav_stub_task_crud.py','docs/engineering/work_orders/PROJECT_OPERATION_RECEIPTS_2026_12_02.md','.github/workflows/ci.yml','frontend-nextjs/components/TaskManagement.tsx','frontend-nextjs/lib/project-write-intent.ts','frontend-nextjs/lib/__tests__/project-write-intent.test.ts','frontend-nextjs/components/__tests__/TaskManagement.test.tsx','frontend-nextjs/tests/components/task-management-data-loading.test.tsx','frontend-nextjs/tests/contracts/task-project-public-boundary.cjs','frontend-nextjs/pages/api/v1/projects/operations/[operation_id]/reconcile.ts']
def snapshot():return {f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
before=snapshot();results={}
for version in ('3.11','3.14'):
 assert shutil.disk_usage('/private/tmp').free>10*2**30,'Preserve laptop headroom'
 p=run/version;p.mkdir();env={k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG') if k in os.environ};env.update(TESTING='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(root/'backend'),DATABASE_URL='sqlite:///'+str(p/'startup.db'),SECRET_KEY='synthetic-recorded-validation',ATOM_DATA_DIR=str(p/'data'),ATOM_LANCEDB_PATH=str(p/'lance'),LANCEDB_URI=str(p/'lance'),ATOM_OFFICE_DIR=str(p/'office'))
 args=['/usr/local/bin/python'+version,'-m','pytest','-c','/dev/null','--noconftest','-p','no:cacheprovider','backend/tests/test_web_projects_durable_boundary.py','backend/tests/test_nav_stub_task_crud.py','backend/tests/test_graduation_recorded_validation_contract.py','backend/tests/unit/test_constitutional_validator.py','backend/tests/test_ci_backend_lane_contract.py::test_every_existing_backend_command_environment_and_setup_is_preserved','backend/tests/test_ci_backend_lane_contract.py::test_lineage_ownership_is_single_lane','backend/tests/test_ci_backend_lane_contract.py::test_required_backend_check_waits_for_all_lanes_even_on_failure','-q','--tb=short','--basetemp='+str(p/'worlds'),'--junitxml='+str(p/'junit.xml')]
 (run/'STATUS.json').write_text(json.dumps({'phase':'running','version':version,'source':source,'completed':results})+'\n')
 with (p/'pytest.log').open('w') as out:done=subprocess.run(args,cwd=root,env=env,stdout=out,stderr=subprocess.STDOUT,timeout=120)
 counts={'passed':0,'failed':0,'errors':0,'skipped':0}
 for c in ET.parse(p/'junit.xml').iter('testcase'):
  k='failed' if c.find('failure') is not None else 'errors' if c.find('error') is not None else 'skipped' if c.find('skipped') is not None else 'passed';counts[k]+=1
 changes=[f for f,h in before.items() if snapshot()[f]!=h]
 results[version]={'exit_code':done.returncode,'counts':counts,'source_changes':changes};print(json.dumps({'version':version,**results[version]}),flush=True)
 if done.returncode or changes:break
assert snapshot()==before
(run/'STATUS.json').write_text(json.dumps({'phase':'complete','source':source,'results':results,'hashes':before,'scope':'Real mounted router and scratch SQLite with controlled authenticated-user dependency; project operation receipts/replay, effect states, caller ownership, authority/material races and existing regressions. No browser, real-token, PostgreSQL/multi-worker or whole-family qualification.'},indent=2)+'\n')
assert len(results)==2 and all(x['exit_code']==0 and x['counts']['passed']==133 and not x['source_changes'] for x in results.values()),results
