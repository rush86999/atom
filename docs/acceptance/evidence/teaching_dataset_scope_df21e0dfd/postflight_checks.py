"""Verify source/artifact Git objects and retained test evidence; no app imports."""
from pathlib import Path
import subprocess,json,argparse,xml.etree.ElementTree as ET
parser=argparse.ArgumentParser();parser.add_argument('--worktree',action='store_true');args=parser.parse_args()
packet=Path(__file__).resolve().parent;repo=packet.parents[3]
def git(*a):return subprocess.check_output(['git','-C',str(repo),*a],text=True).strip()
manifest=json.loads((packet/'MANIFEST.json').read_text())
for ref in manifest['source_refs']:
 actual=git('rev-parse',ref['commit_prefix']+':'+ref['path'])
 assert actual.startswith(ref['blob_prefix']),ref
for ref in manifest['artifacts']:
 path=packet/ref['path']
 actual=git('hash-object',str(path)) if args.worktree else git('rev-parse','HEAD:'+str(path.relative_to(repo)))
 assert actual.startswith(ref['blob_prefix']),ref['path']
def cases(path):return list(ET.parse(packet/path).getroot().iter('testcase'))
def bad(rows):return sorted((x.get('classname') or '')+'::'+(x.get('name') or '') for x in rows if x.find('failure') is not None or x.find('error') is not None)
b=cases('scope-baseline/junit.xml');assert len(b)==6 and len(bad(b))==4
f=cases('first-focused/junit.xml');assert len(f)==35 and not bad(f)
f=cases('extended-311/junit.xml');assert len(f)==57 and not bad(f) and not any(x.find('skipped') is not None for x in f)
for cohort,count in [('learning_readers',129),('learning_review_routes',187),('native_source',29)]:
 a=cases('extended-311/affected/baseline/'+cohort+'/junit.xml');b=cases('extended-311/affected/candidate/'+cohort+'/junit.xml')
 assert len(a)==len(b)==count and bad(a)==bad(b)
 ids=lambda rows:sorted((x.get('classname') or '')+'::'+(x.get('name') or '') for x in rows)
 assert ids(a)==ids(b)
 assert len(bad(a))==(7 if cohort=='learning_readers' else 0)
assert len(bad(cases('ci-registration/negative.xml')))==1
assert len(cases('ci-registration/fixed.xml'))==3 and not bad(cases('ci-registration/fixed.xml'))
p=json.loads((packet/'PYTHON314_SETUP.public.json').read_text());assert p['tests_executed']==0 and p['runtime_result']=='not_evaluated'
q=json.loads((packet/'PYTHON314_RETRY_SETUP.public.json').read_text());assert q['tests_executed']==0 and q['runtime_result']=='not_evaluated'
print(json.dumps({'phase':'passed','mode':'worktree' if args.worktree else 'Git HEAD','source_refs':len(manifest['source_refs']),'artifacts':len(manifest['artifacts']),'focused_311':57,'affected_each':345,'baseline_failures_each':7,'new_failures':0,'python314_runtime_qualification':False,'application_imports':0,'DB_provider_model_calls':0,'app_complete':False}))
