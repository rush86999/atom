import os,sys,json,socket,hashlib
from pathlib import Path
base=Path(__file__).parent
sys.path.insert(0,'/private/tmp/atom-project-write-claims-20261202/backend')
connect=socket.socket.connect
def deny(self,address):
 if self.family in (socket.AF_INET,socket.AF_INET6):raise PermissionError('No outbound transport in controlled teaching proof')
 return connect(self,address)
socket.socket.connect=deny
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from core.student_learning_service import get_agent_lessons,format_lessons_block
from core.models import AgentRegistry
meta=json.loads((base/'scope.json').read_text());engine=create_engine('sqlite:///'+str(base/'world/learn.db'));Session=sessionmaker(bind=engine)
with Session() as db:
 rows={}
 for label,agent,workspace in [('own',meta['agent'],meta['workspace']),('sibling',meta['sibling'],meta['workspace']),('foreign_workspace',meta['foreign_agent'],meta['foreign_workspace'])]:
  lessons=get_agent_lessons(db,agent,query='annual prepay exception',workspace_id=workspace)
  rows[label]={'ids':[e['id'] for e in lessons],'block':format_lessons_block(lessons)}
 journal=db.get(AgentRegistry,meta['agent']).configuration
engine.dispose()
print(json.dumps({'pid':os.getpid(),'rows':rows,'journal':journal}))
