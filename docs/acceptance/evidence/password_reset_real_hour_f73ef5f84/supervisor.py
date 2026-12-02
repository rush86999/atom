from pathlib import Path
import subprocess,os,json,time,datetime,shutil
base=Path(__file__).parent;assert not (base/'state.private.json').exists(),'Never restart issuance or reset the real clock'
env={k:os.environ[k] for k in ['HOME','PATH','TMPDIR','LANG','ATOM_EVIDENCE_SOURCE_ROOT'] if k in os.environ};env['PYTHONDONTWRITEBYTECODE']='1'
def run(phase):
 with (base/(phase+'.private.stdout')).open('w') as out,(base/(phase+'.private.stderr')).open('w') as err:
  p=subprocess.run(['/usr/local/bin/python3.11',str(base/'worker.py'),phase],cwd=base,env=env,stdout=out,stderr=err,timeout=120)
 assert p.returncode==0,'Worker failed in '+phase+'; preserve originals, do not restart issuance'
def status(phase,**kw):
 r={'phase':phase,'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'model_calls':0,'application_worker_running':False,**kw};(base/'STATUS.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r),flush=True)
try:
 assert shutil.disk_usage('/private/tmp').free>10.5*2**30
 run('initial');initial=json.loads((base/'initial.json').read_text());state=json.loads((base/'state.private.json').read_text());expiry=datetime.datetime.fromisoformat(state['expiry_utc']);near=False;last=0
 while True:
  now=datetime.datetime.now(datetime.timezone.utc);elapsed=time.monotonic()-state['issued_monotonic'];remaining=(expiry-now).total_seconds()
  if not near and 20<remaining<40:run('near_expiry');near=True
  if remaining<-5 and elapsed>3605:break
  if time.monotonic()-last>300:status('waiting_real_elapsed_time',expiry_utc=state['expiry_utc'],elapsed_monotonic_seconds=elapsed,near_expiry_captured=near);last=time.monotonic()
  time.sleep(5)
 assert near,'Pre-expiry checkpoint missed; no precision qualification'
 run('finish');finish=json.loads((base/'finish.json').read_text());assert finish['elapsed_monotonic_seconds']>=3600
 status('passed_real_hour_boundary',initial=initial,near_expiry=json.loads((base/'near_expiry.json').read_text()),finish=finish,app_complete=False)
except Exception as exc:
 status('root_attention_required',error_class=type(exc).__name__,reason=str(exc));raise
