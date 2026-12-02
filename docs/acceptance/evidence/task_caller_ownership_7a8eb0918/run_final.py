from pathlib import Path
import os,subprocess,json,hashlib,shutil,xml.etree.ElementTree as ET
root=Path('/private/tmp/atom-project-write-claims-20261202');out=Path(__file__).parent
files=['backend/core/user_task_service.py','backend/api/nav_stub_routes.py','backend/tests/test_nav_stub_task_crud.py','backend/tests/api/test_chat_task_durability.py','backend/tests/test_web_projects_durable_boundary.py']
def snap():return {f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
before=snap();results={}
for version in ['3.11','3.14']:
 assert shutil.disk_usage('/private/tmp').free>10*2**30
 folder=out/version;folder.mkdir(exist_ok=False)
 env={k:os.environ[k] for k in ['HOME','PATH','TMPDIR','LANG'] if k in os.environ}
 env.update(TESTING='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(root/'backend'),DATABASE_URL='sqlite:///'+str(folder/'startup.db'),SECRET_KEY='synthetic-task-ownership',ATOM_DATA_DIR=str(folder/'data'),ATOM_LANCEDB_PATH=str(folder/'lance'),LANCEDB_URI=str(folder/'lance'),ATOM_OFFICE_DIR=str(folder/'office'))
 args=['/usr/local/bin/python'+version,'-m','pytest','-c','/dev/null','--noconftest','-p','no:cacheprovider',*files[2:],'-q','--basetemp',str(folder/'pytest'),'--junitxml',str(folder/'junit.xml')]
 (out/'STATUS.json').write_text(json.dumps({'phase':'running','version':version,'completed':results})+'\n')
 with (folder/'pytest.log').open('w') as f:r=subprocess.run(args,cwd=root,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=150)
 counts={'passed':0,'failed':0,'errors':0,'skipped':0}
 if (folder/'junit.xml').exists():
  for c in ET.parse(folder/'junit.xml').iter('testcase'):
   k='failed' if c.find('failure') is not None else 'errors' if c.find('error') is not None else 'skipped' if c.find('skipped') is not None else 'passed';counts[k]+=1
 results[version]={'exit_code':r.returncode,'counts':counts,'source_unchanged':before==snap()};print(json.dumps({version:results[version]}),flush=True)
 if r.returncode:break
(out/'STATUS.json').write_text(json.dumps({'phase':'complete','results':results,'source_hashes':before},indent=2)+'\n')
assert len(results)==2 and all(r['exit_code']==0 and r['source_unchanged'] for r in results.values()),results
