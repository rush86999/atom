from pathlib import Path
import os,json,subprocess,hashlib,shutil,shlex
root=Path('/private/tmp/atom-project-write-claims-20261202');run=Path(__file__).parent
source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
assert subprocess.run(['git','diff','--quiet','HEAD','--','backend','frontend-nextjs','.github'],cwd=root).returncode==0
files=['frontend-nextjs/components/TaskManagement.tsx','frontend-nextjs/lib/project-write-intent.ts','frontend-nextjs/lib/__tests__/project-write-intent.test.ts','frontend-nextjs/components/__tests__/TaskManagement.test.tsx','frontend-nextjs/tests/components/task-management-data-loading.test.tsx','frontend-nextjs/tests/contracts/task-project-public-boundary.cjs','frontend-nextjs/pages/api/v1/projects/operations/[operation_id]/reconcile.ts','.github/workflows/ci.yml']
def snapshot():return {f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in files}
before=snapshot();yaml=(root/'.github/workflows/ci.yml').read_text();line=next(x.strip() for x in yaml.splitlines() if x.strip().startswith('npx jest lib/__tests__/project-write-intent.test.ts '));jest=['node','node_modules/jest/bin/jest.js',*shlex.split(line)[2:],'--no-cache','--cacheDirectory='+str(run/'jest-cache')]
stages=[('jest',jest),('proxy',['node','--test','tests/contracts/task-project-public-boundary.cjs']),('tsc',['node','node_modules/typescript/bin/tsc','--noEmit','--incremental','false'])]
results={};env={k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG') if k in os.environ};env.update(CI='1',NEXT_TELEMETRY_DISABLED='1')
for name,args in stages:
 assert shutil.disk_usage('/private/tmp').free>10*2**30,'Preserve laptop headroom'
 (run/'STATUS.json').write_text(json.dumps({'phase':'running','stage':name,'source':source,'completed':results})+'\n')
 with (run/(name+'.log')).open('w') as out:r=subprocess.run(args,cwd=root/'frontend-nextjs',env=env,stdout=out,stderr=subprocess.STDOUT,timeout=180)
 results[name]={'exit_code':r.returncode,'source_changes':[f for f,h in before.items() if snapshot()[f]!=h]};print(json.dumps({'stage':name,**results[name]}),flush=True)
 if r.returncode or results[name]['source_changes']:break
(run/'STATUS.json').write_text(json.dumps({'phase':'complete','source':source,'results':results,'source_hashes':before,'scope':'Exact existing frontend CI task/project selection plus added retained-intent tests; real proxy handlers with controlled fetch; TypeScript. React/MSW is not served browser or real-token qualification.'},indent=2)+'\n')
assert len(results)==3 and all(r['exit_code']==0 and not r['source_changes'] for r in results.values()),results
