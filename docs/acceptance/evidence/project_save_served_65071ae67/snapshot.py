import sqlite3,json,sys
from pathlib import Path
p=Path(sys.argv[1]);assert p.is_file()
with sqlite3.connect('file:'+str(p)+'?mode=ro',uri=True) as db:
 rows=db.execute('select id,name,workspace_id from service_projects order by id').fetchall()
 receipts=db.execute("select id,action,resource,user_id from saas_audit_logs where action in ('project_create','project_update') order by id").fetchall()
 counts={t:db.execute('select count(*) from '+t).fetchone()[0] for t in ['users','workspaces','tenants']}
print(json.dumps({'projects':[dict(zip(['id','name','workspace_id'],r)) for r in rows],'receipts':[dict(zip(['id','action','resource','user_id'],r)) for r in receipts],'counts':counts}))
