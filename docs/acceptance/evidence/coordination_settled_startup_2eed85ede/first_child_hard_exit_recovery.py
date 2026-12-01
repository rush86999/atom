import asyncio,json,socket,os
from pathlib import Path
from contextlib import contextmanager
root=Path(__file__).parent
def deny(*args,**kwargs):raise AssertionError('External transport forbidden')
socket.socket.connect=deny;socket.socket.connect_ex=deny;socket.getaddrinfo=deny
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import core.database as database
engine=create_engine('sqlite:///'+str(root/'recovery.db'))
database.engine=engine;database.SessionLocal=sessionmaker(bind=engine,expire_on_commit=False)
@contextmanager
def session():
 with database.SessionLocal() as db:yield db
database.get_db_session=session
from core.generic_agent import GenericAgent
import core.generic_agent as generic
from core.react_models import ReActStep
from core.governance_tier import admitted_coordination_declaration
from core.agent_governance_service import AgentGovernanceService
from core.episode_service import EpisodeService
from unittest.mock import AsyncMock
calls=[]
async def reasoning(self,*args,**kwargs):
 assert self.id=='a1', 'Finished specialist must never re-run'
 assert admitted_coordination_declaration(agent_id=self.id) is None, 'Planning must never repeat'
 value=json.loads(args[0])
 assert value['prior_specialist_outputs']==[{'agent_id':'coord-own2','output':'Actual controlled output: coord-own2'}],value
 calls.append(self.id)
 return ReActStep(thought='Controlled remaining-specialist transport',final_answer='Actual controlled output: a1')
async def allowed(*args,**kwargs):return {'allowed':True}
class World:
 def __init__(self,*args,**kwargs):pass
 async def recall_experiences(self,*args,**kwargs):return {'experiences':[]}
 async def record_experience(self,*args,**kwargs):return None
GenericAgent._react_step=reasoning
GenericAgent._check_budget_before_react=allowed
AgentGovernanceService._check_budget_async=allowed
generic.WorldModelService=World
EpisodeService.create_episode_from_execution=AsyncMock(return_value=None)
from core.information_wait import drain_accepted_information_waits
from core.canvas_coordination_execution import read_original_coordination,FINAL_ACTION
from core.models import AgentJob,AgentExecution,AuditLog
result=asyncio.run(drain_accepted_information_waits(batch_size=1))
with database.SessionLocal() as db:
 report=read_original_coordination(db,user_id='member-1',operation_id='agent:canvas-coordinate:phase-resume-coord-own2')
 counts={'jobs':db.query(AgentJob).count(),'executions':db.query(AgentExecution).count(),'receipts':db.query(AuditLog).filter_by(action=FINAL_ACTION).count()}
second=asyncio.run(drain_accepted_information_waits(batch_size=1))
(root/'RESULT.json').write_text(json.dumps({'pid':os.getpid(),'source':'2eed85edeba79a89314f057c22008cb32fc2dbde','recovery':result,'second':second,'report':report,'counts':counts,'remaining_generation_calls':calls},indent=2)+'\n')
assert report['status']=='verified' and report['data']['status']=='completed',report
assert counts=={'jobs':5,'executions':5,'receipts':1},counts
assert second['resumed']==0,second
assert calls==['a1'],calls
print('Fresh-process next original specialist completed once; finished work and planning preserved')
