"""Agent attribution for canonical planning's real batch embedding ledger path.

Transport/pricing are controlled; admission and settlement use scratch TokenUsage.
This supplies attribution only, not execution authority or dynamic-plan acceptance.
"""
import asyncio
from types import SimpleNamespace
import pytest
from core.models import AgentRegistry
from core.llm_service import LLMService
from tests.test_goal9_physical_attempts import (_seed,_pricing,_make_handler,_attempt_rows,host,TENANT,WORKSPACE)
pytest_plugins=('tests.test_goal9_physical_attempts',)


@pytest.mark.parametrize('provider',['openai','cohere'])
def test_service_batch_attributes_original_agent_before_transport_and_settlement(host,monkeypatch,tmp_path,provider):
 _seed(host,spend=0.0)
 agent_id='planning-embedding-agent'
 with host.Session() as db:
  db.add(AgentRegistry(id=agent_id,name='Planning embedding owner',category='Operations',
   module_path='core.generic_agent',class_name='GenericAgent',status='intern',
   tenant_id=TENANT,workspace_id=WORKSPACE))
  db.commit()
 _pricing(monkeypatch,lambda model,i,o:float(i)*0.000001)
 seen=[]
 async def transport(**kwargs):
  rows=_attempt_rows(host)
  assert len(rows)==1
  row=rows[0]
  seen.append({'attempt_id':row.attempt_id,'agent_id':row.agent_id,'status':row.reservation_status})
  assert row.agent_id==agent_id and row.reservation_status=='active'
  assert row.tenant_id==TENANT and row.workspace_id==WORKSPACE
  if provider=='openai':
   return SimpleNamespace(data=[SimpleNamespace(embedding=[1.0,0.0]),SimpleNamespace(embedding=[0.0,1.0])],usage=SimpleNamespace(prompt_tokens=7))
  return SimpleNamespace(embeddings=[[1.0,0.0],[0.0,1.0]],meta=SimpleNamespace(billed_units=SimpleNamespace(input_tokens=7)))
 client=SimpleNamespace(embeddings=SimpleNamespace(create=transport)) if provider=='openai' else SimpleNamespace(embed=transport)
 model='text-embedding-3-small' if provider=='openai' else 'embed-english-v3.0'
 handler=_make_handler(monkeypatch,tmp_path,{provider:[model]},async_={provider:client})
 service=object.__new__(LLMService)
 service._workspace_id=WORKSPACE
 service._tenant_id=TENANT
 monkeypatch.setattr(service,'_get_handler',lambda **kwargs:handler)
 vectors=asyncio.run(service.generate_embeddings_batch(['query need','key offer'],model=model,agent_id=agent_id))
 assert vectors==[[1.0,0.0],[0.0,1.0]] and len(seen)==1
 row=_attempt_rows(host)[0]
 assert row.agent_id==agent_id and row.attempt_id==seen[0]['attempt_id']
 assert row.provider_id==provider and row.model_name==model
 assert row.reservation_status=='settled' and row.prompt_tokens==7
 assert row.cost_usd==pytest.approx(7*0.000001)
