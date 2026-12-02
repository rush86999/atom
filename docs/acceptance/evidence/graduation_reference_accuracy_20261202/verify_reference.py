"""Source-only reference verification: no app imports, databases or providers."""
from pathlib import Path
import argparse,ast,json,re
parser=argparse.ArgumentParser()
parser.add_argument('--source-root',type=Path,required=True)
args=parser.parse_args();root=args.source_root.resolve()
doc=(root/'docs/agents/graduation.md').read_text()
service=ast.parse((root/'backend/core/agent_graduation_service.py').read_text())
cls=next(n for n in service.body if isinstance(n,ast.ClassDef) and n.name=='AgentGraduationService')
methods={n.name:n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
blocks=list(re.finditer(r'```python\n([\s\S]*?)```',doc));calls=[]
for match in blocks:
 code=match.group(1)
 compile(code,'reference-block','exec',flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
 for n in ast.walk(ast.parse(code)):
  if not (isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name) and n.func.value.id=='service'):continue
  assert n.func.attr in methods,n.func.attr
  method=methods[n.func.attr];params=[a.arg for a in method.args.args if a.arg!='self']
  supplied=set(params[:len(n.args)])|{k.arg for k in n.keywords}
  required=params[:len(params)-len(method.args.defaults)]
  assert set(required)<=supplied,(n.func.attr,required,supplied)
  assert all(k.arg in params or k.arg in {a.arg for a in method.args.kwonlyargs} for k in n.keywords)
  if {'tenant_id','workspace_id'}<=set(params):assert {'tenant_id','workspace_id'}<=supplied
  calls.append(n.func.attr)
assert len(blocks)==15
model=ast.parse((root/'backend/core/models.py').read_text())
episode=next(n for n in model.body if isinstance(n,ast.ClassDef) and n.name=='AgentEpisode')
fields={n.targets[0].id for n in episode.body if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name)}
assert {'task_description','topics','metadata_json','constitutional_score','human_intervention_count'}<=fields
assert not {'title','description','human_edits','metadata'}&fields
for bad in ['episode.human_edits =','episode.constitutional_score = compliance_result','@celery.task','context={"episode_count": 12, "readiness_score": 0.75, ...}']:assert bad not in doc
assert doc.count('**Illustrative integration pseudocode (not executable setup)**:')==3
ns={}
ep=ast.parse((root/'backend/core/episode_service.py').read_text())
thresholds=next(n for n in ep.body if isinstance(n,ast.ClassDef) and n.name=='ReadinessThresholds')
exec(compile(ast.Module(body=[thresholds],type_ignores=[]),'actual-thresholds','exec'),ns)
for file in ['backend/core/governance/policy_engine.py','backend/core/governance/dynamic_governance.py']:
 tree=ast.parse((root/file).read_text())
 for node in tree.body:
  if isinstance(node,ast.ImportFrom):assert node.module in {'enum','typing','core.episode_service','core.governance.policy_engine'}
  if isinstance(node,ast.Import):assert all(x.name=='re' for x in node.names)
 tree.body=[n for n in tree.body if not (isinstance(n,ast.ImportFrom) and (n.module or '').startswith('core.'))]
 exec(compile(tree,file,'exec'),ns)
block=next(m.group(1) for m in blocks if 'from core.governance import DynamicGovernanceManager' in m.group(1))
tree=ast.parse(block);tree.body=[n for n in tree.body if not isinstance(n,ast.ImportFrom)]
exec(compile(tree,'policy-example-only','exec'),ns)
assert ns['decision'].allowed and ns['decision'].requires_human
assert not ns['manager'].decide(agent_id='synthetic',action='graduate_to_intern',layer=ns['GovernanceLayer'].OPERATIONAL,context={'episode_count':12,'readiness_score':1.0}).allowed
print(json.dumps({'phase':'passed','python_blocks_compiled':len(blocks),'service_calls_signature_and_scope_checked':len(calls),'mapped_episode_fields_checked':True,'policy_example_operational_and_strategic_assertions_passed':True,'missing_context_refused':True,'application_imports':0,'database_or_provider_calls':0,'scope':'Static compilation/signature/scope/model inspection plus actual pure policy code with frozen thresholds. No execution of ORM/auth/graduation/browser/model workflows; domain pseudocode is explicitly excluded from executable examples. Whole DOCS-REF-01 remains open.'}))
