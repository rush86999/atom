"""Compare real pytest failure IDs on one disposable CI runner; no app imports.

Raw pytest failures remain in logs/JUnit and result codes. A passing comparison
means identical selected baseline/candidate failure sets, never zero failures.
"""
from pathlib import Path
import subprocess,os,json,sys,xml.etree.ElementTree as ET
COHORTS={'learning_readers': ['backend/tests/test_shared_lesson_reference_freshness.py', 'backend/tests/core/test_student_learning_service.py', 'backend/tests/core/test_generic_agent_worktime_lessons.py', 'backend/tests/test_lesson_scope.py', 'backend/tests/test_teaching_point_editing.py', 'backend/tests/test_artifact_teaching_context.py', 'backend/tests/test_workspace_lesson_recall.py', 'backend/tests/test_ci_backend_lane_contract.py::test_every_existing_backend_command_environment_and_setup_is_preserved', 'backend/tests/test_ci_backend_lane_contract.py::test_lineage_ownership_is_single_lane', 'backend/tests/test_ci_backend_lane_contract.py::test_required_backend_check_waits_for_all_lanes_even_on_failure'], 'learning_review_routes': ['backend/tests/test_conversation_learning.py', 'backend/tests/test_conversation_learning_routes.py', 'backend/tests/test_conversation_learning_current_authority.py', 'backend/tests/test_conversation_learning_authority_writers.py', 'backend/tests/test_conversation_learning_authority_consumers.py', 'backend/tests/test_conversation_learning_proposal_peer.py', 'backend/tests/test_conversation_learning_proposal_faults.py', 'backend/tests/test_conversation_learning_latest_projection.py'], 'native_source': ['backend/tests/test_native_lesson_source_freshness.py', 'backend/tests/api/test_conversation_learning_native_chat.py']}
BASE="45f0a5318d15fa40d52a84e991253c813f3f1fa1"
root=Path(os.environ["GITHUB_WORKSPACE"]).resolve()
out=Path(os.environ["RUNNER_TEMP"])/"teaching-scope-results"/"affected"
out.mkdir(parents=True,exist_ok=False)
base=Path(os.environ["RUNNER_TEMP"])/"teaching-scope-baseline-checkout"
subprocess.run(["git","fetch","--no-tags","--depth=1","origin",BASE],cwd=root,check=True)
subprocess.run(["git","worktree","add","--detach",str(base),BASE],cwd=root,check=True)
EXPECTED={"learning_readers":129,"learning_review_routes":187,"native_source":29}
results={}
for variant,source in [("baseline",base),("candidate",root)]:
 results[variant]={}
 for name,files in COHORTS.items():
  dest=out/variant/name;dest.mkdir(parents=True)
  world=Path(os.environ["RUNNER_TEMP"])/("teaching-unit-"+variant+"-"+name)
  world.mkdir(exist_ok=False)
  env=dict(os.environ)
  env.update(TESTING="1",PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",PYTHONDONTWRITEBYTECODE="1",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",PYTHONPATH=str(source/"backend"),DATABASE_URL="sqlite:///"+str(world/"startup.db"),ATOM_DATA_DIR=str(world/"data"),ATOM_LANCEDB_PATH=str(world/"lance"),LANCEDB_URI=str(world/"lance"),ATOM_OFFICE_DIR=str(world/"office"))
  args=[sys.executable,"-m","pytest","-c","/dev/null","--rootdir",str(source/"backend"),"-p","no:cacheprovider","-p","pytest_asyncio.plugin",*files,"-vv","--tb=short","--durations=10","--basetemp",str(world/"tests"),"--junitxml",str(dest/"junit.xml")]
  (dest/"command.json").write_text(json.dumps(args,indent=2)+"\n")
  with (dest/"pytest.log").open("w") as log:
   run=subprocess.run(args,cwd=source,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=900)
  if not (dest/"junit.xml").exists():raise RuntimeError("No JUnit; setup/test outcome cannot be classified")
  tree=ET.parse(dest/"junit.xml").getroot();cases=list(tree.iter("testcase"))
  if len(cases)!=EXPECTED[name]:raise RuntimeError("Unexpected selected case count; setup/collection must be classified")
  if run.returncode not in (0,1):raise RuntimeError("Pytest setup/collection/process error; not a regression result")
  identity=lambda c:(c.get("classname") or "")+"::"+(c.get("name") or "")
  failures=sorted(identity(c) for c in cases if c.find("failure") is not None or c.find("error") is not None)
  value={"exit_code":run.returncode,"tests":len(cases),"failure_ids":failures,"case_ids":sorted(identity(c) for c in cases),"source":subprocess.check_output(["git","rev-parse","HEAD"],cwd=source,text=True).strip()}
  results[variant][name]=value
  (out/"RESULTS.json").write_text(json.dumps(results,indent=2)+"\n")
  print(json.dumps({"variant":variant,"cohort":name,"tests":len(cases),"failures":len(failures),"exit_code":run.returncode}),flush=True)
comparison={name:{"same_case_ids":results["baseline"][name]["case_ids"]==results["candidate"][name]["case_ids"],"same_failure_ids":results["baseline"][name]["failure_ids"]==results["candidate"][name]["failure_ids"]} for name in COHORTS}
passed=all(all(v.values()) for v in comparison.values())
(out/"COMPARISON.json").write_text(json.dumps({"matched":passed,"comparison":comparison,"zero_failure_claim":False,"scope":"Identical selected baseline/candidate case and failure IDs in this hosted Python3.11 environment; not whole app or model quality."},indent=2)+"\n")
raise SystemExit(0 if passed else 1)
