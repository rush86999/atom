from pathlib import Path
import subprocess,os,json,hashlib,datetime,shutil,xml.etree.ElementTree as ET
root=Path('/private/tmp/atom-canvas-handoff-authority-20261201');run=Path(__file__).parent
assert shutil.disk_usage('/private/tmp').free>200*2**20
files=['tests/test_agent_job_task_approval_process.py::test_actual_process_task_permission_recovery_preserves_original_identity[before_claim-1-True]']
paths=['backend/tests/test_coordination_phase_context.py','backend/core/coordination_planning.py','backend/tests/test_lead_personal_information_answer.py','backend/tests/test_agent_job_readback.py','backend/core/agent_task_admission_resume.py','backend/tests/test_admitted_maturity_preflight.py','backend/tests/test_admitted_action_maturity_boundary.py','backend/core/agent_access.py','backend/core/governance_tier.py','backend/core/agent_governance_service.py','backend/core/dytopo_router.py','backend/tests/test_canvas_coordination_strategy_work.py','backend/core/coordinated_strategy_service.py','backend/tests/test_strategy_selector_snapshot.py','backend/tests/test_covpush_w85_strategy.py','backend/core/agent_coordination.py','backend/api/agent_coordination_routes.py','backend/tests/test_canvas_coordination_public_work.py','backend/tests/test_agent_generic_information_wait.py','backend/core/llm/model_provenance.py','backend/tests/test_canvas_coordination_canonical_work.py','backend/tests/test_canvas_coordination_original_admission.py','backend/core/canvas_coordination_execution.py','backend/core/canvas_run_resource.py','backend/tests/test_canvas_handoff_write_contract.py','backend/tests/test_agent_complete_output_readback.py','backend/core/generic_agent.py','backend/api/agent_routes.py','backend/core/agent_decision_write_service.py','backend/core/models.py','backend/tests/conftest.py','backend/tests/test_agent_run_outcome_join_contract.py']
def snapshot():return {f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in paths}
source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip();before=snapshot()
args=['/usr/local/bin/python3.11','-m','pytest','-p','no:randomly','-p','no:rerunfailures','-p','canvas_comparison_guard',*files,'-q','--tb=short','--timeout=180','--timeout-method=signal','--basetemp='+str(run/'worlds'),'--junitxml='+str(run/'junit.xml')]
env={k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG') if k in os.environ};env.update(TESTING='1',DATABASE_URL='sqlite:///'+str(run/'startup.db'),SECRET_KEY='synthetic-handoff-parent-check',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='/private/tmp/canvas-affected-comparison-20261130:'+str(root/'backend'))
(run/'START.json').write_text(json.dumps({'source':source,'argv':args,'hashes':before,'controls':'worker-local external transport blocked; actual correction model disabled; explicit doubles allowed'},indent=2)+'\n')
with (run/'pytest.log').open('w') as out:
 p=subprocess.Popen(args,cwd=root/'backend',env=env,stdout=out,stderr=subprocess.STDOUT)
 (run/'STATUS.json').write_text(json.dumps({'phase':'running','pid':p.pid,'source':source},indent=2)+'\n');code=p.wait()
counts={'passed':0,'failed':0,'errors':0,'skipped':0}
if (run/'junit.xml').exists():
 for case in ET.parse(run/'junit.xml').iter('testcase'):
  category='failed' if case.find('failure') is not None else 'errors' if case.find('error') is not None else 'skipped' if case.find('skipped') is not None else 'passed';counts[category]+=1
after=snapshot();result={'phase':'complete','source':source,'exit_code':code,'counts':counts,'source_changes':[f for f in paths if before[f]!=after[f]],'at':datetime.datetime.now(datetime.timezone.utc).isoformat()};(run/'STATUS.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result));raise SystemExit(code if not result['source_changes'] else 99)
