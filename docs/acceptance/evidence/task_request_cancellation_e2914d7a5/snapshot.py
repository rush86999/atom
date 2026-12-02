import sqlite3,json,sys
from pathlib import Path
p=Path(sys.argv[1]);assert p.is_file()
with sqlite3.connect('file:'+str(p)+'?mode=ro',uri=True) as db:
 rows=db.execute('select id,title,user_id,tenant_id,status from tasks order by id').fetchall()
 receipts=db.execute("select id,action,resource,user_id from saas_audit_logs where action in ('task_create','task_update','task_delete','task_request_cancelled') order by id").fetchall()
 counts={t:db.execute('select count(*) from '+t).fetchone()[0] for t in ['users','workspaces','tenants','service_projects']}
print(json.dumps({'tasks':[dict(zip(['id','title','user_id','tenant_id','status'],r)) for r in rows],'receipts':[dict(zip(['id','action','resource','user_id'],r)) for r in receipts],'counts':counts}))
