"""Hosted-only native extraction comparison; raw failures are never relabeled."""
from pathlib import Path
import json,os,shutil,subprocess,sys,xml.etree.ElementTree as ET
assert os.environ.get('GITHUB_ACTIONS')=='true' and sys.platform=='linux','Hosted Linux runner required'
assert os.environ.get('GITHUB_REPOSITORY')=='rush86999/atom','Repository identity mismatch'
root=Path(os.environ['GITHUB_WORKSPACE']).resolve()
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==os.environ['GITHUB_SHA']
out=Path(os.environ['RUNNER_TEMP'])/'native-extraction-results'
assert not out.exists();out.mkdir()
BASE_PREFIX='2d16f56c166b'
BASE=subprocess.check_output(['git','rev-parse','--verify',BASE_PREFIX+'^{commit}'],cwd=root,text=True).strip()
assert len(BASE)==40 and BASE.startswith(BASE_PREFIX),'Unresolved frozen baseline'
base=Path(os.environ['RUNNER_TEMP'])/'native-extraction-baseline'
assert not base.exists()
subprocess.run(['git','worktree','add','--detach',str(base),BASE],cwd=root,check=True,stdout=subprocess.DEVNULL)
COHORTS={
 'producer':['test_document_extraction_refusal_contract.py','test_root_document_parse_honesty.py','test_document_export.py','test_document_upload_persistence_outcome.py','test_document_content_namespace_identity.py','test_lead_document_export_authority.py','test_lead_document_export_nullable_scope.py'],
 'budget':['test_extraction_budget_and_versioning.py'],
 'sources':['test_document_derived_dataset_lineage.py','test_generic_source_answer_contract.py','test_uploaded_source_continuation_identity.py','test_lead_wait_source_progress_and_extraction.py','test_agent_generic_information_wait_process.py'],
}
# Same carried controls on both runtimes. Current-version fixtures deliberately
# resolve their prefix from each runtime (baseline4/candidate5); old/mismatched
# identities remain negative controls. No production implementation is copied.
for name in sorted({p for group in COHORTS.values()for p in group}|{'extraction_fixtures.py'}):
 shutil.copy2(root/'backend/tests'/name,base/'backend/tests'/name)
# The same test-only child-interpreter leaf is carried to baseline as well.
worker = Path("backend/tests/process_support/generic_information_wait_process_worker.py")
shutil.copy2(root/worker, base/worker)
results={}
for variant,source in [('baseline',base),('candidate',root)]:
 results[variant]={}
 for name,files in COHORTS.items():
  dest=out/variant/name;dest.mkdir(parents=True)
  world=Path(os.environ['RUNNER_TEMP'])/('native-extraction-'+variant+'-'+name);assert not world.exists();world.mkdir()
  env=dict(os.environ);env.update(TESTING='1',PYTEST_VERSION='ci',PYTHON_DOTENV_DISABLED='1',ENVIRONMENT='testing',SECRET_KEY='ci-test-secret-key',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',PYTHONPATH=str(source/'backend'),DATABASE_URL='sqlite:///'+str(world/'startup.db'),ATOM_DATA_DIR=str(world/'data'),ATOM_LANCEDB_PATH=str(world/'lance'),LANCEDB_URI=str(world/'lance'),ATOM_OFFICE_DIR=str(world/'office'))
  args=[sys.executable,'-m','pytest','-c','/dev/null','--rootdir',str(source/'backend'),'-p','no:cacheprovider','-p','pytest_asyncio.plugin','-p','tests.controlled_network_guard',*['backend/tests/'+p for p in files],'-vv','--tb=short','--basetemp',str(world/'cases'),'--junitxml',str(dest/'junit.xml')]
  (dest/'command.json').write_text(json.dumps(args,indent=2)+'\n')
  with (dest/'pytest.log').open('w')as log:
   proc=subprocess.run(args,cwd=source,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1500)
  assert proc.returncode in (0,1),'Collection/process error is not a comparable test result'
  assert (dest/'junit.xml').exists(),'Missing JUnit'
  cases=list(ET.parse(dest/'junit.xml').getroot().iter('testcase'));assert cases,'No cases'
  identity=lambda c:(c.get('classname')or'')+'::'+(c.get('name')or'')
  failures=sorted(identity(c)for c in cases if c.find('failure')is not None)
  errors=sorted(identity(c)for c in cases if c.find('error')is not None)
  skips=sorted(identity(c)for c in cases if c.find('skipped')is not None)
  passed=sum(c.find('failure')is None and c.find('error')is None and c.find('skipped')is None for c in cases);assert passed,'No meaningful passing control'
  row={'source':subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,text=True).strip(),'tests':len(cases),'passed':passed,'exit_code':proc.returncode,'case_ids':sorted(identity(c)for c in cases),'failure_ids':failures,'error_ids':errors,'skip_ids':skips}
  results[variant][name]=row;(out/'RESULTS.json').write_text(json.dumps(results,indent=2)+'\n');print(json.dumps({'variant':variant,'cohort':name,'tests':len(cases),'passed':passed,'failures':len(failures),'errors':len(errors),'skips':len(skips)}),flush=True)
comparisons={k:{'same_case_ids':results['baseline'][k]['case_ids']==results['candidate'][k]['case_ids'],'no_new_failure_ids':set(results['candidate'][k]['failure_ids'])<=set(results['baseline'][k]['failure_ids']),'no_new_error_ids':set(results['candidate'][k]['error_ids'])<=set(results['baseline'][k]['error_ids']),'same_skip_ids':results['baseline'][k]['skip_ids']==results['candidate'][k]['skip_ids']}for k in COHORTS}
critical={}
for cohort,module,expected in [('producer','test_document_extraction_refusal_contract',29),('budget','test_extraction_budget_and_versioning',19)]:
 cases=list(ET.parse(out/'candidate'/cohort/'junit.xml').getroot().iter('testcase'));selected=[c for c in cases if(c.get('classname')or'').endswith(module)]
 critical[module]={'cases':len(selected),'expected':expected,'all_passed':len(selected)==expected and all(c.find('failure')is None and c.find('error')is None and c.find('skipped')is None for c in selected)}
report={'comparison':comparisons,'critical_complete_files':critical,'matched':all(all(v.values())for v in comparisons.values())and all(v['all_passed']for v in critical.values()),'scope':'Same carried controls; current-version fixture prefix is runtime-relative, not byte-identical across version4/5. Baseline failures remain raw. No whole-app/model/live-provider proof.'}
(out/'COMPARISON.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
raise SystemExit(0 if report['matched']else 1)
