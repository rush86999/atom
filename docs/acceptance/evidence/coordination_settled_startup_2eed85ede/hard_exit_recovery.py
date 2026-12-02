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
async def no_generation(*args,**kwargs):raise AssertionError('Completed child must not execute again')
GenericAgent.execute=no_generation
from core.information_wait import drain_accepted_information_waits
from core.canvas_coordination_execution import read_original_coordination,FINAL_ACTION
from core.models import AgentJob,AgentExecution,AuditLog
result=asyncio.run(drain_accepted_information_waits(batch_size=1))
with database.SessionLocal() as db:
 report=read_original_coordination(db,user_id='member-1',operation_id='agent:canvas-coordinate:phase-resume-a1')
 counts={'jobs':db.query(AgentJob).count(),'executions':db.query(AgentExecution).count(),'receipts':db.query(AuditLog).filter_by(action=FINAL_ACTION).count()}
second=asyncio.run(drain_accepted_information_waits(batch_size=1))
(root/'RESULT.json').write_text(json.dumps({'pid':os.getpid(),'source':'2eed85edeba79a89314f057c22008cb32fc2dbde','recovery':result,'second':second,'report':report,'counts':counts},indent=2)+'\n')
assert report['status']=='verified' and report['data']['status']=='completed',report
assert counts=={'jobs':5,'executions':5,'receipts':1},counts
assert second['resumed']==0,second
print('Fresh-process original-team finalization passed; no child execution permitted')
