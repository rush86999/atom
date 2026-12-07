import asyncio,json,math,platform,statistics,subprocess,sys,time
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from core.agent_governance_service import AgentGovernanceService
from core.models import AgentRegistry,Base,Tenant
output=Path(sys.argv[1])
engine=create_engine(f"sqlite:///{output.with_suffix('.sqlite')}")
Base.metadata.create_all(engine)
sessions=sessionmaker(bind=engine)
with sessions() as db:
    db.add(Tenant(id='default', name='Benchmark', subdomain='benchmark', budget_limit_usd=100.0))
    for identity,status in [('bench-allowed','autonomous'),('bench-review','student')]:
        db.add(AgentRegistry(id=identity,name=identity,category='testing',module_path='test.module',
            class_name='BenchmarkAgent',status=status,workspace_id='default',confidence_score=.95))
    db.commit()

def timed(service,i):
    expected=i%2==0
    start=time.perf_counter_ns()
    result=service.can_perform_action('bench-allowed' if expected else 'bench-review','create_workflow')
    elapsed=time.perf_counter_ns()-start
    assert result['allowed'] is expected, result
    assert result['requires_human_approval'] is not expected, result
    return elapsed

def summary(data):
    ordered=sorted(data)
    return {'count':len(data),'median_ms':statistics.median(data)/1e6,
            'p95_ms':ordered[math.ceil(len(data)*.95)-1]/1e6,
            'p99_ms':ordered[math.ceil(len(data)*.99)-1]/1e6}
async def main():
    new_session=[]
    for i in range(500):
        with sessions() as db:
            new_session.append(timed(AgentGovernanceService(db),i))
    with sessions() as db:
        service=AgentGovernanceService(db)
        for i in range(100): timed(service,i)
        warm=[timed(service,i) for i in range(2000)]
    report={'source':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
       'platform':platform.platform(),'python':platform.python_version(),'action':'create_workflow',
       'new_session':summary(new_session),'reused_session':summary(warm),
       'new_session_samples_ns':new_session,'reused_session_samples_ns':warm,
       'scope':'Alternating allow/review SQLite decision service calls, normal budget entry point. New ORM session is not a cold process or cold disk. No HTTP, providers, or enrolled task profile.'}
    output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if not k.endswith('_ns')}))
asyncio.run(main())
