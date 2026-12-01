from pathlib import Path
import subprocess,os,json,hashlib,xml.etree.ElementTree as ET
r=Path(__file__).parent;root=Path('/private/tmp/atom-dytopo-cycle-guard-20261201');records=[]
for label,exe,paths,pythonpath in [
 ('base_compat311','/usr/local/bin/python3.11',[str(r/'base/test_compat_class.py')],str(r/'base/module')),
 ('fixed311','/usr/local/bin/python3.11',[str(root/'backend/tests/unit/test_dytopo_router.py'),str(root/'backend/tests/unit/test_dytopo_cycle_contract.py'),str(r/'fixed/test_compat_class.py')],str(root/'backend')),
 ('fixed314','/usr/local/bin/python3.14',[str(root/'backend/tests/unit/test_dytopo_router.py'),str(root/'backend/tests/unit/test_dytopo_cycle_contract.py'),str(r/'fixed/test_compat_class.py')],str(root/'backend'))]:
 env={k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG') if k in os.environ};env.update(TESTING='1',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=pythonpath)
 args=[exe,'-m','pytest','-p','no:randomly','-p','no:rerunfailures','-o','addopts=','--asyncio-mode=auto','--confcutdir='+str(root/'backend/tests/unit'),*paths,'-q','--tb=short','--junitxml='+str(r/(label+'.xml'))]
 with (r/(label+'.log')).open('w') as log:code=subprocess.run(args,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT).returncode
 cases=list(ET.parse(r/(label+'.xml')).iter('testcase'));counts={'passed':sum(c.find('failure') is None and c.find('error') is None and c.find('skipped') is None for c in cases),'failed':sum(c.find('failure') is not None for c in cases),'errors':sum(c.find('error') is not None for c in cases),'skipped':sum(c.find('skipped') is not None for c in cases)};records.append(dict(label=label,exit_code=code,counts=counts));print(records[-1],flush=True)
 (r/'STATUS.json').write_text(json.dumps({'records':records,'terminal':len(records)==3,'model_provider_calls':0,'sql_connections':0},indent=2)+'\n')
 if code:raise SystemExit(code)
