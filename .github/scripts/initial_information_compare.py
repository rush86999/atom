"""Compare real pytest failure IDs on one disposable CI runner; no app imports.

Raw pytest failures remain in logs/JUnit and result codes. A passing comparison
means identical selected baseline/candidate failure sets, never zero failures.
"""
from pathlib import Path
import subprocess,os,json,sys,xml.etree.ElementTree as ET
COHORTS={'routes': ['backend/tests/test_assignment_routes.py', 'backend/tests/test_assignment_external_reply_identity.py', 'backend/tests/test_assignment_gap_reply_identity.py'], 'executor_plan': ['backend/tests/test_assignment_executor.py', 'backend/tests/test_deterministic_assignment_plan.py', 'backend/tests/test_assignment_step_inputs.py', 'backend/tests/test_assignment_readiness.py', 'backend/tests/test_goal_projection_boundaries.py'], 'lifecycle': ['backend/tests/test_task_lifecycle.py', 'backend/tests/test_task_lifecycle_denial.py', 'backend/tests/test_goal_plan_validation.py', 'backend/tests/test_accepted_assignment_gate.py', 'backend/tests/test_boot_recovery_not_gated_by_scheduler.py']}
BASE="26737dbd9f4b5b35a68e02c4d4a76d5a19dde444"
COHORTS['employee_proposal_patch'] = [
 'backend/tests/test_employee_proposal.py',
 'backend/tests/test_employee_patch_invariants.py',
]
root=Path(os.environ["GITHUB_WORKSPACE"]).resolve()
out=Path(os.environ["RUNNER_TEMP"])/"initial-information-results"/"affected"
out.mkdir(parents=True,exist_ok=False)
base=Path(os.environ["RUNNER_TEMP"])/"initial-information-baseline-checkout"
subprocess.run(["git","fetch","--no-tags","--depth=1","origin",BASE],cwd=root,check=True)
subprocess.run(["git","worktree","add","--detach",str(base),BASE],cwd=root,check=True)
results={}
for variant,source in [("baseline",base),("candidate",root)]:
 results[variant]={}
 for name,files in COHORTS.items():
  dest=out/variant/name;dest.mkdir(parents=True)
  world=Path(os.environ["RUNNER_TEMP"])/("initial-information-affected-unit-"+variant+"-"+name)
  world.mkdir(exist_ok=False)
  env=dict(os.environ)
  env.update(TESTING="1",PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",PYTHONDONTWRITEBYTECODE="1",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",PYTHONPATH=str(source/"backend"),DATABASE_URL="sqlite:///"+str(world/"startup.db"),ATOM_DATA_DIR=str(world/"data"),ATOM_LANCEDB_PATH=str(world/"lance"),LANCEDB_URI=str(world/"lance"),ATOM_OFFICE_DIR=str(world/"office"))
  args=[sys.executable,"-m","pytest","-c","/dev/null","--rootdir",str(source/"backend"),"-p","no:cacheprovider","-p","pytest_asyncio.plugin",*files,"-vv","--tb=short","--durations=10","--basetemp",str(world/"tests"),"--junitxml",str(dest/"junit.xml")]
  (dest/"command.json").write_text(json.dumps(args,indent=2)+"\n")
  with (dest/"pytest.log").open("w") as log:
   run=subprocess.run(args,cwd=source,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1200)
  if not (dest/"junit.xml").exists():raise RuntimeError("No JUnit; setup/test outcome cannot be classified")
  tree=ET.parse(dest/"junit.xml").getroot();cases=list(tree.iter("testcase"))
  if not cases:raise RuntimeError("No selected cases; setup/collection must be classified")
  if run.returncode not in (0,1):raise RuntimeError("Pytest setup/collection/process error; not a regression result")
  identity=lambda c:(c.get("classname") or "")+"::"+(c.get("name") or "")
  failures=sorted(identity(c) for c in cases if c.find("failure") is not None or c.find("error") is not None)
  passed=sum(c.find("failure") is None and c.find("error") is None and c.find("skipped") is None for c in cases)
  if not passed:raise RuntimeError("No meaningful passing control in cohort; do not certify setup failure equivalence")
  value={"passed":passed,"exit_code":run.returncode,"tests":len(cases),"failure_ids":failures,"case_ids":sorted(identity(c) for c in cases),"source":subprocess.check_output(["git","rev-parse","HEAD"],cwd=source,text=True).strip()}
  results[variant][name]=value
  (out/"RESULTS.json").write_text(json.dumps(results,indent=2)+"\n")
  print(json.dumps({"variant":variant,"cohort":name,"tests":len(cases),"failures":len(failures),"exit_code":run.returncode}),flush=True)
comparison={name:{"same_case_ids":results["baseline"][name]["case_ids"]==results["candidate"][name]["case_ids"],"same_failure_ids":results["baseline"][name]["failure_ids"]==results["candidate"][name]["failure_ids"]} for name in COHORTS}
passed=all(all(v.values()) for v in comparison.values())
(out/"COMPARISON.json").write_text(json.dumps({"matched":passed,"comparison":comparison,"zero_failure_claim":False,"scope":"Identical selected baseline/candidate case and failure IDs in this hosted Python3.11 environment; not whole app or model quality."},indent=2)+"\n")
raise SystemExit(0 if passed else 1)
