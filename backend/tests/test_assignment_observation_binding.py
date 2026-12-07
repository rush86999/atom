"""Bind the exact open question with a real durable provider enrollment."""

import asyncio
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from core.assignment_executor import AssignmentExecutor, NeedsContext, default_adapter_registry
from core.assignment_launch_write_service import admit_original_launch
from core import assignment_observation_intake as intake
from core.assignment_observation_binding import bind_question_source
from core.assignment_plan import new_assignment, new_step
from core.goals.goal_run_service import GoalRunService
from core.goals.goal_service import GoalService
from core.models import GoalRun, TenantSetting, User, WorkflowExecution
from core.task_lifecycle import TaskLifecycle, TaskLifecycleError
from core.workflow_event_source_enrollment import enroll_source
from core.workflow_event_observation import store_observation
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_binding import binding_world
from tests.test_workflow_event_source_http import http_world, save_rule, setup_source
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world


@pytest.mark.parametrize("delivery", [
    "sealed", "employee", "typed", "typed_restart", "changed_wait", "webhook", "catchup", "restart",
    pytest.param("served", marks=pytest.mark.skipif(
        os.getenv("ATOM_ASSIGNMENT_REPLY_BROWSER") != "1",
        reason="explicit isolated served assignment browser world required",
    )),
])
def test_bind_verified_mailbox_to_exact_original_question(request, monkeypatch, tmp_path, delivery):
    if delivery in ("webhook", "catchup", "served", "restart"):
        mailbox_client, factory, provider, _, adapter = request.getfixturevalue("http_world")
        enrollment, callback, item = setup_source(mailbox_client, provider)
        save_rule(mailbox_client, condition=None)
    else:
        factory, _, args, _ = request.getfixturevalue("binding_world")
        enrollment = asyncio.run(enroll_source(**args))
    assert enrollment["status"] == "registered"
    scope = dict(workspace_id="workspace", tenant_id="tenant", session_factory=factory)
    runs = GoalRunService(**scope)
    lifecycle = TaskLifecycle(runs, GoalService(**scope))
    registry = default_adapter_registry.clone()

    async def missing_price(inputs, context):
        reply = (context.get("step") or {}).get("external_response")
        if reply:
            return {
                "status": "applied", "value": reply["response"],
                "summary": "Unit price received", "data": {"unit_price": reply["response"]},
            }
        raise NeedsContext({
            "concept": "unit_price",
            "reason": "Waiting for the supplier price",
            "question": "What is the unit price?",
            "kind": "missing_evidence",
            "waiting": {"state": "waiting_for_external", "event": "email",
                        "correlation_id": "original-wait", "resume_on": "response"},
        })

    registry.register("test.wait_bound_price", missing_price)
    executor = AssignmentExecutor(lifecycle, adapters=registry)
    plan = new_assignment(
        objective="Calculate the total", employee_id="owner",
        tenant_id="tenant", workspace_id="workspace",
        authorized_actions=["retrieve"], steps=[new_step(
            step_id="price", title="Await price", operation_type="retrieve",
            adapter="test.wait_bound_price", effect="read_only",
        )],
    )
    if delivery in ("typed", "typed_restart"):
        plan["budget"]["max_steps"] = 2
        plan["steps"] = [new_step(
            step_id="price", title="Await price", operation_type="retrieve",
            adapter="assignment.wait", effect="read_only", max_attempts=1,
            inputs={
                "fact": "supplier unit price", "subject": "SC-1",
                "party": "vendor@example.invalid", "correlation_id": "original-wait",
                "expected_answer_type": "price", "blocks_operation": "quote_calculation",
            },
        )]

    continuations = []
    if delivery in ("employee", "typed", "typed_restart"):
        plan["provenance"].update(started_from="employee_objective", use_model=True)
        plan["completion_criteria"] = [{
            "criterion_id": "business_result:supplier-quote", "kind": "business_result",
            "required": True, "verifier": "business_result",
            "requirement_id": "supplier-quote",
        }]
        plan["business_requirements"] = [{
            "requirement_id": "supplier-quote", "operation": "quote_calculation",
        }]

        async def controlled_continuation(self, run_id, **_kwargs):
            original = self.lifecycle.get_assignment(run_id)
            assert original["evidence_recovery"]["status"] == "claimed"
            assert original["steps"][0]["result"]["value"] == "12.50"
            continuations.append(run_id)
            return []

        monkeypatch.setattr(
            AssignmentExecutor, "_continue_accepted_evidence", controlled_continuation)

    async def prepare(_principal):
        return plan, "owner"

    with factory() as db:
        admitted = asyncio.run(admit_original_launch(
            db, actor_user=SimpleNamespace(id="owner"), key="source-binding-thread",
            payload={"objective": plan["objective"]}, prepare=prepare,
            executor_factory=lambda _: executor,
        ))
    assert admitted["status"] == "verified", admitted
    run_id = admitted["data"]["run_id"]
    asyncio.run(executor.execute(run_id))
    task = lifecycle.get_task(run_id)
    if delivery in ("typed", "typed_restart"):
        assert not task["task_revision"]["unresolved"]
        question = {"question_id": "price"}
        assert runs.get_run(run_id)["waiting_on"]["assignment_wait"]["question_id"] is None
    else:
        question = task["task_revision"]["unresolved"][0]
    kwargs = dict(
        actor_id="owner", connection_id="connection",
        registration_id=enrollment["operation_id"], event_type="message.created",
        expected_sender="Vendor@example.invalid", answer_kind="number",
        expires_at=(datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
        expected_task_version=task["task_version"],
    )

    if delivery == "changed_wait":
        from core import workflow_event_source_registration as registrations

        read = registrations.read_delivery_registration

        def replace_wait(*args, **kwargs):
            result = read(*args, **kwargs)
            runs.set_wait(run_id, {"event": "email", "match_exact": {"correlation_id": "peer-wait"}})
            return result

        monkeypatch.setattr(registrations, "read_delivery_registration", replace_wait)
        with pytest.raises(TaskLifecycleError):
            bind_question_source(lifecycle, run_id, question["question_id"], **kwargs)
        assert lifecycle.get_task(run_id) == task
        with factory() as db:
            assert db.query(TenantSetting).filter(
                TenantSetting.setting_key.startswith("assignment_observation_wait:")
            ).count() == 0
        assert runs.get_run(run_id)["waiting_on"]["match_exact"]["correlation_id"] == "peer-wait"
        return

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import assignment_routes

    app = mailbox_client.app if delivery == "served" else FastAPI()
    app.include_router(assignment_routes.router)
    app.dependency_overrides[assignment_routes.get_current_user] = lambda: SimpleNamespace(id="owner")
    if delivery != "served":
        monkeypatch.setattr(assignment_routes, "_scoped_run", lambda *_: runs.get_run(run_id))
    monkeypatch.setattr(assignment_routes, "_executor", lambda _: executor)
    endpoint = f"{assignment_routes.router.prefix}/{run_id}/questions/{question['question_id']}/reply-source"
    payload = {key: value for key, value in kwargs.items() if key not in {"actor_id", "event_type"}}
    if delivery == "served":
        from tests.test_assignment_launch_browser_recovery import _actual_panel_recovers_original

        with factory() as db:
            owner = db.get(User, "owner")
        app.dependency_overrides[assignment_routes.get_current_user] = lambda: owner
        browser_setup = {}

        def qualify(page, origin, _open_context):
            from playwright.sync_api import expect

            def lose_response(route):
                if route.request.method != "POST":
                    route.continue_()
                    return
                response = route.fetch()
                browser_setup["status"] = response.status
                browser_setup["input"] = route.request.post_data_json
                browser_setup["saved"] = response.json()
                route.abort("failed")

            page.route("**" + endpoint, lose_response)
            page.goto(f"{origin}/assignments?run={run_id}&question={question['question_id']}",
                      wait_until="domcontentloaded", timeout=90000)
            page.get_by_role("button", name="Wait for a mailbox reply").click(timeout=60000)
            page.get_by_label("Enrolled mailbox").select_option("connection")
            page.get_by_label("Expected sender email").fill("vendor@example.invalid")
            page.get_by_label("Answer type").select_option("number")
            deadline = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
            page.get_by_label("Reply deadline").fill(deadline)
            page.get_by_role("button", name="Set up reply").click()
            expect(page.get_by_role("button", name="Retry reply setup")).to_be_enabled(timeout=30000)
            assert browser_setup.get("status") == 200
            page.unroute("**" + endpoint)
            page.reload(wait_until="domcontentloaded")
            with page.expect_response(
                lambda response: endpoint in response.url and response.request.method == "GET",
            ) as recovered:
                page.get_by_role("button", name="Recover reply marker").click(timeout=60000)
            assert recovered.value.status == 200
            token = browser_setup["saved"]["correlation_token"]
            assert recovered.value.json()["correlation_token"] == token
            expect(page.get_by_text(f"[atom-reply:{token}]", exact=True)).to_be_visible()

        _actual_panel_recovers_original(
            {"client": mailbox_client, "current": {"user": owner}, "factory": factory},
            tmp_path, monkeypatch, recipient_request=qualify,
        )
        payload = browser_setup["input"]

    with TestClient(app) as client:
        if delivery in ("typed", "typed_restart"):
            assert client.post(endpoint, json={
                **payload, "expected_sender": "other@example.invalid",
            }).status_code == 409
        setup = client.post(endpoint, json=payload)
        assert setup.status_code == 200, setup.text
        assert setup.headers["Cache-Control"] == "no-store"
        result = setup.json()
        bound_task = lifecycle.get_task(run_id)
        recovery = client.post(endpoint, json=payload)
        assert recovery.status_code == 200, recovery.text
        assert recovery.json() == result
        readback = client.get(endpoint)
        assert readback.status_code == 200
        assert readback.headers["Cache-Control"] == "no-store"
        assert readback.json() == {**result, "answer_kind": "number"}
        public = executor.status(run_id)
        public_wait = (public["assignment"]["steps"][0] if delivery in ("typed", "typed_restart") else public["open_gaps"][0])
        assert public_wait["verified_reply_source_bound"] is True
        assert "verified_source_binding" not in public_wait
        assert client.post(endpoint, json={**payload, "answer_kind": "text"}).status_code == 409
        app.dependency_overrides[assignment_routes.get_current_user] = lambda: SimpleNamespace(id="peer", workspace_id="workspace", tenant_id="tenant")
        assert client.post(endpoint, json=payload).status_code == 404
        assert client.get(endpoint).status_code == 404
    assert lifecycle.get_task(run_id) == bound_task
    token = result["correlation_token"]
    key = "assignment_observation_wait:" + hashlib.sha256(token.encode("ascii")).hexdigest()
    current_task = lifecycle.get_task(run_id)
    if delivery in ("typed", "typed_restart"):
        current = current_task["assignment"]["steps"][0]
        assert current["status"] == "waiting"
    else:
        current = current_task["task_revision"]["unresolved"][0]
        assert current["status"] == "open"
    binding = current["verified_source_binding"]
    assert binding["wait_correlation_id"] == "original-wait"
    assert binding["expected_sender"] == "vendor@example.invalid"
    with factory() as db:
        indexed = db.query(TenantSetting).filter_by(setting_key=key).one()
        assert json.loads(indexed.setting_value)["binding"] == binding
        assert token not in indexed.setting_value


    from core import workflow_event_source_registration as registrations
    document = registrations.read_delivery_registration(
        "connection", enrollment["operation_id"], db_factory=factory,
    )
    monkeypatch.setattr(
        intake, "AssignmentExecutor", lambda lifecycle: AssignmentExecutor(lifecycle, adapters=registry),
    )

    from core.workflow_event_intake import admit_verified_observation
    from core.workflow_event_source_catchup import _receipts

    occurred = {}

    def sealed(message_id, sender, content):
        arguments = dict(
            document=document, event_type="message.created", provider_event_id=message_id,
            guard=lambda db: registrations.claim_delivery_registration(db, document),
        )
        observation = store_observation(
            db_factory=factory, **arguments,
            payload={
                "subject": f"Re: Price [atom-reply:{token}]",
                "from": {"emailAddress": {"address": sender}},
                "body": {"contentType": "text", "content": content},
                "run_id": "forged-routing-input",
            },
            occurred_at=occurred.setdefault(message_id, datetime.now(timezone.utc)),
        )
        return observation, arguments

    def accept(message_id, sender, content):
        if delivery in ("webhook", "catchup", "served", "restart"):
            provider.update(message_id=message_id, sender=sender, content=content,
                            subject=f"Re: Price [atom-reply:{token}]",
                            message_body={"contentType": "html", "content": "<p>Answer: 999.00</p>"})
            if delivery == "catchup" and message_id == "exact-answer" and not occurred:
                from core.workflow_event_source_catchup import catchup_source_once

                original = adapter.service._make_graph_request.side_effect
                provider["received_at"] = datetime.now(timezone.utc).isoformat()
                occurred[message_id] = provider["received_at"]

                async def missed_message(method, url, access_token, data=None, **options):
                    if "/messages/delta" in url:
                        return {"status": "success", "data": {
                            "value": [{"id": message_id, "createdDateTime": provider["received_at"]}],
                            "@odata.deltaLink": (
                                "https://graph.microsoft.com/v1.0/users/mailbox-one/"
                                "mailFolders/inbox-one/messages/delta?$deltatoken=synthetic"
                            ),
                        }}
                    return await original(method, url, access_token, data, **options)

                adapter.service._make_graph_request.side_effect = missed_message
                recovered = asyncio.run(catchup_source_once(
                    "connection", enrollment["operation_id"], adapter, db_factory=factory,
                ))
                assert recovered == {"status": "caught_up", "items": 1, "reservations": 0}
                with factory() as db:
                    assert db.query(WorkflowExecution).count() == 0
                return {"status": "assignment_reply_accepted"}
            response = mailbox_client.post(callback, json={"value": [
                {**item, "resourceData": {"id": message_id}},
            ]})
            if delivery == "restart" and message_id == "exact-answer" and not occurred:
                assert response.status_code == 503, response.text
                occurred[message_id] = True
                with factory() as db:
                    database = Path(db.get_bind().url.database).resolve()
                    assert database.is_relative_to(tmp_path.resolve())
                committed = lifecycle.get_task(run_id)
                assert committed["assignment"]["steps"][0]["external_response"]["response"] == "12.50"
                assert committed["assignment"]["steps"][0]["status"] != "applied"
                assert runs.get_run(run_id)["status"] == "waiting"
                first = _recover_in_fresh_process(database)
                second = _recover_in_fresh_process(database)
                assert len({os.getpid(), first["pid"], second["pid"]}) == 3
                assert first["calls"] == 1
                assert second["calls"] == 0
                return {"status": "assignment_reply_accepted"}
            assert response.status_code == 200, response.text
            receipt = response.json()
            assert receipt["admitted"] == 0
            with factory() as db:
                assert db.query(WorkflowExecution).count() == 0
            statuses = {"assignment_replies": "assignment_reply_accepted",
                        "duplicates": "already_applied", "ignored": "ignored"}
            assert sum(receipt.get(key, 0) for key in statuses) == 1
            return {"status": next(value for key, value in statuses.items() if receipt.get(key))}
        observation, arguments = sealed(message_id, sender, content)
        assert asyncio.run(_receipts(document, observation, None)) == []
        async def admit():
            from core.assignment_executor import _EVIDENCE_RECOVERY_WAKES

            with factory() as db:
                results = await admit_verified_observation(
                    db, observation=observation, observation_arguments=arguments,
                    session_factory=factory,
                )
            continuation = _EVIDENCE_RECOVERY_WAKES.get(run_id)
            if continuation is not None:
                await continuation
            return results

        results = asyncio.run(admit())
        assert len(results) == 1
        return {"status": results[0]["status"]}

    waiting = lifecycle.get_task(run_id)
    if delivery in ("typed", "typed_restart"):
        manual = executor.record_external_response(
            run_id, "original-wait", response="12.50",
            source="vendor@example.invalid", reply_id="manual-price",
        )
        assert manual["status"] == "reply_scope_conflict"
        assert lifecycle.get_task(run_id) == waiting
    assert accept("wrong-sender", "unrelated@example.invalid", "Answer: 12.50")["status"] == "ignored"
    assert accept("incomplete-answer", "vendor@example.invalid", "Answer: later")["status"] == "ignored"
    assert lifecycle.get_task(run_id) == waiting
    assert runs.get_run(run_id)["status"] == "waiting"
    if delivery == "sealed":
        expiry = datetime.fromisoformat(binding["expires_at"])
        occurred["late-arrival"] = expiry + timedelta(seconds=1)
        assert accept("late-arrival", "vendor@example.invalid", "Answer: 12.50")["status"] == "ignored"
        occurred["late-collection"] = datetime.now(timezone.utc)

        class AfterDeadline(datetime):
            @classmethod
            def now(cls, tz=None):
                return expiry + timedelta(seconds=1)

        with monkeypatch.context() as clock:
            clock.setattr(intake, "datetime", AfterDeadline)
            assert accept("late-collection", "vendor@example.invalid", "Answer: 12.50")["status"] == "ignored"
        assert lifecycle.get_task(run_id) == waiting

    if delivery == "webhook":
        provider.update(
            message_id="exact-answer", sender="vendor@example.invalid",
            content="Answer: 12.50", reply_version="peer-version",
        )
        changed = mailbox_client.post(callback, json={"value": [
            {**item, "resourceData": {"id": "exact-answer"}},
        ]})
        assert changed.status_code == 503
        assert lifecycle.get_task(run_id) == waiting
        del provider["reply_version"]
    if delivery == "restart":
        def lose_wake(*_args, **_kwargs):
            raise RuntimeError("Interrupted after reply commit and before wake")

        monkeypatch.setattr(AssignmentExecutor, "_wake_run", lose_wake)
    if delivery == "typed_restart":
        async def lost_before_dispatch(*args, **kwargs):
            raise RuntimeError("worker stopped before operation claim")

        with monkeypatch.context() as loss:
            loss.setattr(AssignmentExecutor, "_run_step", lost_before_dispatch)
            with pytest.raises(RuntimeError, match="worker stopped before operation claim"):
                accept("exact-answer", "vendor@example.invalid", "Answer: 12.50")
        durable = lifecycle.get_task(run_id)["assignment"]["steps"][0]
        assert durable["status"] == "running"
        assert durable["external_response"]["response"] == "12.50"
        assert durable["operation_id"] is None
        persist_assignment = AssignmentExecutor._persist_assignment

        def lost_after_binding(self, run_id, assignment, rationale):
            persist_assignment(self, run_id, assignment, rationale)
            if rationale == "step price operation bound":
                raise RuntimeError("worker stopped after operation binding")

        with monkeypatch.context() as loss:
            loss.setattr(AssignmentExecutor, "_persist_assignment", lost_after_binding)
            restarted = AssignmentExecutor(lifecycle, adapters=registry)
            with pytest.raises(RuntimeError, match="worker stopped after operation binding"):
                asyncio.run(restarted.recover_ready_assignments())
        bound = lifecycle.get_task(run_id)["assignment"]["steps"][0]["operation_id"]
        assert bound
        restarted = AssignmentExecutor(lifecycle, adapters=registry)
        asyncio.run(restarted.recover_ready_assignments())
        persisted = lifecycle.get_assignment(run_id)
        assert persisted["budget"]["steps_started"] == 2
        assert persisted["steps"][0]["operation_id"] == bound
    else:
        result = accept("exact-answer", "vendor@example.invalid", "Answer: 12.50")
        assert result == {"status": "assignment_reply_accepted"}
    executed = lifecycle.get_task(run_id)
    step = executed["assignment"]["steps"][0]
    assert step["status"] == "applied"
    assert step["result"]["value"] == "12.50"
    assert step["external_response"]["reply_id"].startswith("provider-observation:")
    replay = accept("exact-answer", "vendor@example.invalid", "Answer: 12.50")
    assert replay == {"status": "already_applied"}
    if delivery == "sealed":
        with monkeypatch.context() as clock:
            clock.setattr(intake, "datetime", AfterDeadline)
            assert accept("exact-answer", "vendor@example.invalid", "Answer: 12.50") == {
                "status": "already_applied",
            }
            occurred["different-reply"] = expiry - timedelta(seconds=1)
            assert accept("different-reply", "vendor@example.invalid", "Answer: 99.00")["status"] == "ignored"
    assert lifecycle.get_task(run_id) == executed
    assert continuations == ([run_id] if delivery in ("employee", "typed", "typed_restart") else []), {
        "status": executed["assignment"]["status"],
        "evidence": executor._unconsumed_evidence_key(executed),
        "marker": executed["assignment"].get("evidence_recovery"),
    }
    if delivery == "catchup":
        from core.workflow_event_source_catchup import _state, catchup_source_once

        current_source = registrations.read_delivery_registration(
            "connection", enrollment["operation_id"], db_factory=factory,
        )
        stored_proofs = _state(current_source)["last_coverage"]["assignment_replies"]
        assert len(stored_proofs) == 1
        assert next(iter(stored_proofs.values()))["run_id"] == run_id
        with factory() as db:
            run = db.get(GoalRun, run_id)
            damaged = copy.deepcopy(run.parameters)
            damaged["task_lifecycle"]["assignment"]["steps"][0]["reply_receipts"] = []
            run.parameters = damaged
            db.commit()
        before_calls = list(provider["calls"])
        with pytest.raises(registrations.SourceRegistrationError, match="SOURCE_CATCHUP_UNAVAILABLE"):
            asyncio.run(catchup_source_once(
                "connection", enrollment["operation_id"], adapter, db_factory=factory,
            ))
        assert provider["calls"] == before_calls
        assert registrations.read_delivery_registration(
            "connection", enrollment["operation_id"], db_factory=factory,
        ) == current_source


_RECOVERY_CHILD = """
import asyncio
import json
import os
import socket

original_connect = socket.socket.connect
def offline(sock, endpoint):
    if isinstance(endpoint, tuple):
        raise AssertionError("Recovery must not contact a service")
    return original_connect(sock, endpoint)
socket.socket.connect = offline

from core.assignment_executor import default_adapter_registry
from core.assignment_recovery import recover_active_assignments_at_startup

calls = []
async def resume_price(inputs, context):
    reply = context["step"]["external_response"]
    assert reply["response"] == "12.50"
    assert reply["reply_id"].startswith("provider-observation:")
    calls.append(reply["reply_id"])
    return {"status": "applied", "value": reply["response"], "summary": "Unit price received"}

default_adapter_registry.register("test.wait_bound_price", resume_price)
asyncio.run(recover_active_assignments_at_startup())
print("RECOVERY " + json.dumps({"pid": os.getpid(), "calls": len(calls)}), flush=True)
"""


def _recover_in_fresh_process(database):
    backend = str(Path(__file__).resolve().parents[1])
    child = subprocess.run(
        [sys.executable, "-c", _RECOVERY_CHILD],
        cwd=backend,
        env={**os.environ, "DATABASE_URL": f"sqlite:///{database}", "PYTHONPATH": backend,
             "TESTING": "1", "PYTHONDONTWRITEBYTECODE": "1", "HF_HUB_OFFLINE": "1",
             "TRANSFORMERS_OFFLINE": "1"},
        capture_output=True, text=True, timeout=60,
    )
    assert child.returncode == 0, child.stderr[-2500:]
    results = [json.loads(line.split(" ", 1)[1]) for line in child.stdout.splitlines()
               if line.startswith("RECOVERY ")]
    assert len(results) == 1
    return results[0]
