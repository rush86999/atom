from pathlib import Path
import sys,asyncio,json,hashlib,subprocess
from types import SimpleNamespace
sys.path.insert(0,'/private/tmp/canvas-affected-comparison-20261130')
import canvas_comparison_guard
from core.dytopo_router import DyTopoRouter
from core.llm_service import LLMService
root=Path('/private/tmp/atom-canvas-handoff-authority-20261201');out=Path(__file__).parent
paths=['backend/core/dytopo_router.py','backend/core/llm_service.py'];hashes={}
for path in paths:
 b=(root/path).read_bytes();assert b==subprocess.check_output(['git','show','4b38f0915:'+path],cwd=root);hashes[path]=hashlib.sha256(b).hexdigest()
real=LLMService.__new__(LLMService);actual=real.generate_structured_response;calls=[]
async def intercepted(*args,**kwargs):
 try:return await actual(*args,**kwargs)
 except TypeError as exc:
  calls.append({'argument_names':sorted(kwargs),'error_class':'TypeError','missing_response_model':'response_model' in str(exc)});raise
real.generate_structured_response=intercepted
class PermissiveDouble:
 async def generate_structured_response(self,**kwargs):return {'query_need':'Synthetic input','key_offer':'Synthetic useful output'}
async def main():
 agent=SimpleNamespace(id='synthetic-specialist',name='Synthetic')
 negative=await DyTopoRouter(db=None,llm=real).extract_descriptor(agent,{})
 valid=await DyTopoRouter(db=None,llm=PermissiveDouble()).extract_descriptor(agent,{})
 assert negative==('','') and len(calls)==1 and calls[0]['missing_response_model']
 assert valid==('Synthetic input','Synthetic useful output')
 result={'source':'4b38f0915','qualification':'negative diagnostic, not repaired acceptance','real_contract_pair':negative,'real_signature_errors':calls,'permissive_double_pair':valid,'provider_calls':0,'constructor_skipped':True,'source_hashes':hashes}
 (out/'RESULT.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
asyncio.run(main())
