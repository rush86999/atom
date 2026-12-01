"""One owned guarded Canvas browser campaign; never a canonical-world launcher."""
from pathlib import Path
import tempfile,subprocess,os,json,hashlib,sys,datetime,shutil
root=Path('/Users/rushiparikh/projects/atom/.worktrees/canvas-context-write-authority-20261130')
control=Path(__file__).parent;label=sys.argv[1];assert label.replace('-','').isalnum()
assert not os.environ.get('ATOM_WORLD_STORAGE_BYPASS'),'Never bypass the world guard'
assert shutil.disk_usage('/private/tmp').free>3.5*2**30,'Insufficient browser disk headroom'
base=Path(tempfile.mkdtemp(prefix=label+'-',dir=control));(control/(label+'.path')).write_text(str(base)+'\n')
provision=subprocess.run(['/usr/local/bin/python3.11',str(root/'scripts/acceptance/provision_isolated_world_store.py'),'--base',str(base),'--name','worlds','--config-dir',str(base/'storage-config')],cwd=root,capture_output=True,text=True)
(base/'provision.json').write_text(provision.stdout);(base/'provision.err').write_text(provision.stderr)
if provision.returncode:raise SystemExit(provision.returncode)
paths=subprocess.check_output(['git','ls-files','backend/core','backend/api','backend/services','backend/integrations','backend/tools','frontend-nextjs/pages','frontend-nextjs/components','frontend-nextjs/lib','frontend-nextjs/hooks','frontend-nextjs/middleware.ts','frontend-nextjs/next.config.js'],cwd=root,text=True).splitlines()
paths.extend(['backend/tests/test_canvas_context_write_authority_contract.py','backend/tests/test_skill_package_delete_truth.py','backend/tests/canvas_no_model_gate.py'])
paths=[p for p in paths if (root/p).is_file()]
def hashes():return {p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths}
before=hashes();source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip();test=control/'test_canvas_attachment_browser.py';test_hash=hashlib.sha256(test.read_bytes()).hexdigest()
args=['/usr/local/bin/python3.11','-m','pytest','-q','-p','no:randomly','-p','no:rerunfailures','-p','tests.canvas_no_model_gate',str(test),*sys.argv[2:],'--basetemp='+str(base/'worlds/browser'),'--tb=short','--timeout=240','--timeout-method=thread']
env={**os.environ,'PATH':'/Users/rushiparikh/.nvm/versions/node/v22.22.3/bin:'+os.environ['PATH'],'TESTING':'1','DATABASE_URL':'sqlite:///'+str(base/'bootstrap.db'),'SECRET_KEY':'synthetic-canvas-browser-owned-key','PYTHONPATH':str(root/'backend'),'ATOM_WORLD_STORAGE_PATHS':str(base/'storage-config')}
(base/'START.json').write_text(json.dumps({'source':source,'arguments':args,'hashes':before,'test_sha256':test_hash,'scope':'controlled served Canvas page; synthetic identity; real routes/SQL; no models'},indent=2)+'\n')
with (base/'browser.log').open('w') as log:
 process=subprocess.Popen(args,cwd=root/'backend',env=env,stdout=log,stderr=subprocess.STDOUT)
 (base/'STATUS.json').write_text(json.dumps({'phase':'running','pid':process.pid,'source':source},indent=2)+'\n');code=process.wait()
changed=[p for p,h in hashes().items() if h!=before[p]]
if hashlib.sha256(test.read_bytes()).hexdigest()!=test_hash:changed.append(str(test))
result={'phase':'complete','source':source,'exit_code':code,'changed':changed,'source_files':len(paths),'scope':'served page and real gateway/routes/SQL only; no live identity/model/provider/PG/multiworker'}
(base/'verification.json').write_text(json.dumps(result,indent=2)+'\n');(base/'STATUS.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({'base':str(base),**result}));raise SystemExit(code if not changed else 99)
