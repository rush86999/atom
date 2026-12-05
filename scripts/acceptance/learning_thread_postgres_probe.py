from datetime import datetime, timezone
import hashlib
import json
import os
import subprocess

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from core.conversation_learning import (
    collect_email_thread_evidence, screened_email_statement_is_current,
)
from core.models import Base, Canvas, CanvasAudit, Tenant, User, Workspace

source = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
expected = "731d9298e"
subprocess.run(["git", "diff", "--exit-code", expected, source, "--", "backend"], check=True)
engine = create_engine(os.environ["LEARNING_PROOF_DATABASE_URL"])
assert engine.dialect.name == "postgresql"
Base.metadata.create_all(engine)
with engine.begin() as conn:
    version = conn.execute(text("select version()")).scalar_one()
    audit_type = conn.execute(text("select data_type from information_schema.columns "
                                   "where table_name='canvas_audit' and column_name='details_json'")).scalar_one()
    assert audit_type == "jsonb"

with Session(engine) as db:
    db.add(Tenant(id="t1", name="Learning test", subdomain="learning-test"))
    db.flush()
    db.add(Workspace(id="w1", name="Learning test", tenant_id="t1"))
    db.flush()
    user = User(id="fixture-user", email="member@example.invalid", first_name="Test",
                last_name="Member", tenant_id="t1", workspace_id="w1", role="member",
                status="active", is_active=True)
    canvas = Canvas(id="fixture-canvas", tenant_id="t1", workspace_id="w1",
                    created_by=user.id, name="Email source", canvas_type="email", status="active")
    db.add_all([user, canvas])
    db.commit()
    def audit(key, thread, message_id, body):
        return CanvasAudit(id=key, canvas_id=canvas.id, tenant_id="t1",
                           canvas_type="email", action_type="import_eml", user_id=user.id,
                           created_at=datetime(2020,1,1,tzinfo=timezone.utc),
                           details_json={"thread_id": thread, "messages": [
                               {"message_id": message_id, "body": body},
                           ]})
    db.add_all([audit(f"unrelated-{n}", f"other-{n}", f"other-{n}", "Unrelated email")
                for n in range(201)])
    source_audit = audit("selected", "selected-thread", "m1", "Approved freight is USD 12.50.")
    db.add(source_audit)
    db.commit()
    evidence = collect_email_thread_evidence(db, user, "selected-thread", audit_limit=1)
    message, = evidence.messages
    assert message.message_id == "m1"
    assert evidence.coverage.source_access == "available"
    assert not evidence.coverage.messages_truncated
    query = dict(owner_id=user.id, thread_id="selected-thread", workspace_id="w1", tenant_id="t1",
                 message_id=message.message_id, revision=message.revision,
                 authored_sha256=hashlib.sha256(message.authored_text.encode()).hexdigest())
    assert screened_email_statement_is_current(db, **query)
    source_audit.details_json = {"thread_id": "selected-thread", "messages": [
        {"message_id": "m1", "body": "Approved freight is USD 15.00."}]}
    db.commit()
with Session(engine) as fresh:
    assert not screened_email_statement_is_current(fresh, **query)
    user = fresh.get(User, query["owner_id"])
    fresh.add(CanvasAudit(id="second", canvas_id="fixture-canvas", tenant_id="t1",
                         canvas_type="email", action_type="import_eml", user_id=user.id,
                         details_json={"thread_id":"selected-thread","messages":[{
                             "message_id":"m2","body":"A second message."}]}))
    fresh.commit()
    assert collect_email_thread_evidence(fresh, user, "selected-thread", audit_limit=1).coverage.messages_truncated
print(json.dumps({"source":source,"postgres":version,"audit_storage":audit_type,"unrelated_audits":201,
                  "selected_thread_read":True,"current_statement_verified":True,
                  "changed_statement_withheld":True,"genuinely_truncated":True,
                  "scope":"isolated PostgreSQL with production ORM metadata and fixture records"}))
engine.dispose()
