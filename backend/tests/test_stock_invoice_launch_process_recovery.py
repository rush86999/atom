"""Real process exits around stock invoice reservation and approval commits."""

import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.workflow_template_routes import router as workflow_template_router
from core.auth import get_current_user
from core.autonomy_policy import create_never_rule
from core.database import get_db
from core.models import AuditLog, GoalRun, HITLAction, WorkflowExecution, Workspace
from tests.test_assignment_routes import route_env


CHILD = r'''
import asyncio
from contextlib import asynccontextmanager
import json
import os
import socket
import sys
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

def external_connection(*args, **kwargs):
    raise AssertionError("Network access is forbidden in the invoice process proof")

original_connect = socket.socket.connect
def connect(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        return external_connection()
    return original_connect(sock, address)

socket.socket.connect = connect
socket.getaddrinfo = external_connection

import core.database as database
import core.execution_state_manager as esm
import core.intervention_service as interventions
import core.workflow_engine as workflows
from core.invoice_launch_attachment import recover_stock_invoice_reservations
from core.models import GoalRun, HITLAction, WorkflowExecution

phase, db_path = sys.argv[1:]
sync_engine = create_engine("sqlite:///" + db_path)
sessions = sessionmaker(bind=sync_engine)
database.get_db_session = workflows.get_db_session = interventions.get_db_session = sessions
async_engine = create_async_engine("sqlite+aiosqlite:///" + db_path)
async_sessions = async_sessionmaker(async_engine)

@asynccontextmanager
async def session():
    async with async_sessions() as db:
        yield db

esm.get_async_db_session = session
workflow_engine = workflows.get_workflow_engine()
workflows.get_connection_manager = lambda: MagicMock(notify_workflow_status=AsyncMock())
workflow_engine._notify_workflow_paused = MagicMock()

async def run():
    if phase == "reserve":
        execution_id, created = await esm.get_state_manager().reserve_invoice_launch(
            "INV-044", idempotency_key="one-reservation",
            identity={"user_id": "lead-1", "workspace_id": "ws-1", "tenant_id": "tenant-1"},
        )
        assert created
        print("INVOICE_PROCESS " + json.dumps({"pid": os.getpid(), "execution_id": execution_id}), flush=True)
        os._exit(73)
    if phase == "approve":
        with sessions() as db:
            action_id = db.query(HITLAction).one().id
        result = await interventions.intervention_service.approve_intervention(action_id, "lead-1")
        assert result["success"], result
        print("INVOICE_PROCESS " + json.dumps({"pid": os.getpid(), "action_id": action_id}), flush=True)
        os._exit(74)

    await recover_stock_invoice_reservations(limit=10)
    with sessions() as db:
        row = db.query(WorkflowExecution).one()
        result = {"pid": os.getpid(), "status": row.status,
                  "execution_id": row.execution_id,
                  "reviews": db.query(HITLAction).count(),
                  "runs": [run.id for run in db.query(GoalRun).all()]}
    print("INVOICE_PROCESS " + json.dumps(result), flush=True)
    await async_engine.dispose()
    sync_engine.dispose()

asyncio.run(run())
'''


def test_stock_invoice_recovers_after_reservation_and_approval_process_exit(route_env, tmp_path):
    with route_env["factory"]() as db:
        db.add(Workspace(id="ws-1", tenant_id="tenant-1", name="Invoices", status="active"))
        db.commit()
        create_never_rule(db, "lead-1", name="Review invoice tasks", match={"domain": ["finance"]})

    child = tmp_path / "invoice_process.py"
    child.write_text(CHILD)
    db_path = route_env["db"].get_bind().url.database
    env = {
        **os.environ, "TESTING": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
    }

    def run(phase, expected=0):
        result = subprocess.run(
            [sys.executable, str(child), phase, db_path],
            env=env, capture_output=True, text=True, timeout=90,
        )
        assert result.returncode == expected, result.stdout + result.stderr
        records = [json.loads(line.removeprefix("INVOICE_PROCESS "))
                   for line in result.stdout.splitlines() if line.startswith("INVOICE_PROCESS ")]
        assert len(records) == 1, result.stdout
        return records[0]

    reserved = run("reserve", expected=73)
    with route_env["factory"]() as db:
        assert db.get(WorkflowExecution, reserved["execution_id"]).status == "PENDING"
        assert db.query(HITLAction).count() == db.query(GoalRun).count() == 0
    paused = run("recover")
    assert paused["execution_id"] == reserved["execution_id"]
    assert paused["status"] == "PAUSED"
    assert paused["reviews"] == 1
    assert paused["runs"] == []
    approved = run("approve", expected=74)
    with route_env["factory"]() as db:
        assert db.get(HITLAction, approved["action_id"]).status == "approved"
        assert db.query(GoalRun).count() == db.query(AuditLog).count() == 0
    attached = run("recover")
    repeated = run("recover")
    assert attached["execution_id"] == repeated["execution_id"] == reserved["execution_id"]
    assert attached["status"] == repeated["status"] == "ATTACHED"
    assert attached["reviews"] == repeated["reviews"] == 1
    assert len(attached["runs"]) == 1
    assert repeated["runs"] == attached["runs"]
    assert len({row["pid"] for row in (reserved, paused, approved, attached, repeated)}) == 5
    app = FastAPI()
    app.include_router(workflow_template_router)
    app.dependency_overrides[get_current_user] = lambda: route_env["current"]["user"]

    def receipt_session():
        with route_env["factory"]() as db:
            yield db

    app.dependency_overrides[get_db] = receipt_session
    receipt_path = f"/api/workflow-templates/executions/{reserved['execution_id']}"
    with TestClient(app) as client:
        for endpoint in ("status", "results"):
            response = client.get(f"{receipt_path}/{endpoint}")
            assert response.status_code == 200, response.text
            receipt = response.json()
            assert receipt["success"] is True
            assert receipt["workflow_id"] == "htn_invoice_followup"
            assert receipt["execution_id"] == reserved["execution_id"]
            assert receipt["status"] == "ATTACHED"
            assert receipt["run_id"] == attached["runs"][0]

    with route_env["factory"]() as db:
        assert db.query(AuditLog).count() == 1
        assert db.query(WorkflowExecution).count() == db.query(GoalRun).count() == 1
