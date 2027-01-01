"""Persisted pause/resume and readback for recurring workflow jobs.

The real ``WorkflowScheduler`` and its SQLite jobstore are used. Only the job
callback is a harmless local counter, so no workflow or network effect runs.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from apscheduler.triggers.cron import CronTrigger
from fastapi import HTTPException

import ai.workflow_scheduler as scheduler_module
from ai.workflow_scheduler import ScheduleControlError, WorkflowScheduler
from core import workflow_endpoints as endpoints
from core.workflow_engine import freeze_execution_scope


FIRED: list[str] = []


async def _counted_fire(
    workflow_id, input_data=None, authorized=False, *, _history_incomplete=False,
):
    FIRED.append(str(workflow_id))


async def _other_fire(workflow_id, input_data=None, authorized=False):
    FIRED.append("other:" + str(workflow_id))


@pytest.fixture(autouse=True)
def _clear_fired():
    FIRED.clear()
    yield
    FIRED.clear()


def _user(
    user_id: str = "u1",
    tenant_id: str = "t1",
    workspace_id: str = "w1",
):
    return SimpleNamespace(
        id=user_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        is_active=True,
        status="active",
    )


def _scoped_input(user, **extra):
    return freeze_execution_scope(
        extra,
        workspace_id=user.workspace_id,
        tenant_id=user.tenant_id,
        user_id=user.id,
    )


def _make_scheduler(db_path, monkeypatch) -> WorkflowScheduler:
    monkeypatch.setattr(
        WorkflowScheduler, "_execute_job", staticmethod(_counted_fire))
    scheduler = WorkflowScheduler(db_url=f"sqlite:///{db_path}")
    scheduler.reschedule_system_pipelines = lambda: None
    scheduler.start()
    return scheduler


def _wire_endpoints(monkeypatch, scheduler):
    monkeypatch.setattr(
        scheduler_module, "workflow_scheduler", scheduler)
    monkeypatch.setattr(
        endpoints,
        "resolve_execution_scope",
        lambda user: {
            "tenant_id": user.tenant_id,
            "workspace_id": user.workspace_id,
            "user_id": user.id,
        },
    )


def _interval_job(scheduler, workflow_id, user, *, authorized=False):
    return scheduler.schedule_workflow(
        workflow_id,
        "interval",
        {"minutes": 60},
        input_data=_scoped_input(user, message="hello"),
        authorized=authorized,
    )


async def _fake_admission(monkeypatch, *, critical=False):
    calls = []

    async def admit(workflow_id, schedule_config, user, db):
        calls.append((workflow_id, schedule_config))
        return {"workflow": {"id": workflow_id}, "critical": critical}

    monkeypatch.setattr(endpoints, "_admit_workflow_schedule", admit)
    return calls


@pytest.mark.asyncio
async def test_pause_resume_readback_and_persisted_state(
        tmp_path, monkeypatch):
    db_path = tmp_path / "controls.db"
    user = _user()
    first = _make_scheduler(db_path, monkeypatch)
    _wire_endpoints(monkeypatch, first)
    try:
        job_id = _interval_job(first, "wf-control", user)
        original = first.scheduler.get_job(job_id)
        assert original is not None and original.next_run_time is not None
        expected_next = original.next_run_time.isoformat()

        readback = await endpoints.get_workflow_schedule_state(
            "wf-control", job_id, user)
        assert readback == {
            "job_id": job_id,
            "workflow_id": "wf-control",
            "state": "active",
            "next_run_time": expected_next,
        }

        paused = await endpoints.pause_workflow_schedule(
            "wf-control", job_id, user)
        assert paused == {
            "job_id": job_id,
            "workflow_id": "wf-control",
            "state": "paused",
            "next_run_time": None,
        }
        assert first.scheduler.get_job(job_id).next_run_time is None
        # Idempotent pause reports the same persisted state and keeps the job.
        assert await endpoints.pause_workflow_schedule(
            "wf-control", job_id, user) == paused
        assert first.scheduler.get_job(job_id) is not None

        first.shutdown()
        first = None

        second = _make_scheduler(db_path, monkeypatch)
        _wire_endpoints(monkeypatch, second)
        try:
            # Persisted paused state is read back after a scheduler restart.
            assert await endpoints.get_workflow_schedule_state(
                "wf-control", job_id, user) == paused

            calls = await _fake_admission(monkeypatch, critical=False)
            resumed = await endpoints.resume_workflow_schedule(
                "wf-control", job_id, user, None)
            assert calls and calls[0][0] == "wf-control"
            assert resumed["job_id"] == job_id
            assert resumed["workflow_id"] == "wf-control"
            assert resumed["state"] == "active"
            assert resumed["next_run_time"] is not None
            actual = second.scheduler.get_job(job_id)
            assert actual.id == job_id
            assert actual.next_run_time.isoformat() == resumed["next_run_time"]
            assert seconds_from_now(resumed["next_run_time"]) > 0
            # Idempotent resume does not shift the persisted next run.
            assert await endpoints.resume_workflow_schedule(
                "wf-control", job_id, user, None) == resumed
        finally:
            second.shutdown()
    finally:
        if first is not None:
            first.shutdown()


def seconds_from_now(value: str) -> float:
    return (
        datetime.fromisoformat(value) - datetime.now(timezone.utc)
    ).total_seconds()


@pytest.mark.asyncio
async def test_wrong_scope_and_workflow_do_not_change_state(
        tmp_path, monkeypatch):
    user = _user()
    scheduler = _make_scheduler(tmp_path / "scope.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        job_id = _interval_job(scheduler, "wf-scope", user)
        before = scheduler.scheduler.get_job(job_id).next_run_time

        with pytest.raises(HTTPException) as exc:
            await endpoints.pause_workflow_schedule(
                "wf-scope", job_id, _user(user_id="u2"))
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await endpoints.get_workflow_schedule_state(
                "wf-scope", job_id, _user(tenant_id="t2"))
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await endpoints.pause_workflow_schedule(
                "wf-other", job_id, user)
        assert exc.value.status_code == 404

        assert scheduler.scheduler.get_job(job_id).next_run_time == before
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_system_oneshot_callback_unscoped_and_missing_jobs_rejected(
        tmp_path, monkeypatch):
    user = _user()
    scheduler = _make_scheduler(tmp_path / "invalid.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        cron = CronTrigger.from_crontab("0 0 1 1 *")
        scoped = _scoped_input(user)

        scheduler.scheduler.add_job(
            _counted_fire, cron,
            args=["wf-system", scoped, False],
            id="system_sales_ingestion", replace_existing=True)
        scheduler.scheduler.add_job(
            _other_fire, cron,
            args=["wf-callback", scoped, False],
            id="job_wf-callback_1", replace_existing=True)
        one_shot = scheduler.schedule_workflow(
            "wf-once", "date",
            {"run_date": datetime.now(timezone.utc) + timedelta(hours=1)},
            input_data=scoped,
        )
        unscoped = scheduler.schedule_workflow(
            "wf-legacy", "interval", {"minutes": 60}, input_data={})
        scheduler.schedule_workflow_interval(
            "job_wf-legacy_none", "wf-legacy-none", 60)

        invalid = [
            ("wf-system", "system_sales_ingestion"),
            ("wf-callback", "job_wf-callback_1"),
            ("wf-once", one_shot),
            ("wf-legacy", unscoped),
            ("wf-legacy-none", "job_wf-legacy_none"),
            ("wf-missing", "job_missing"),
        ]
        for workflow_id, job_id in invalid:
            with pytest.raises(ScheduleControlError) as exc:
                scheduler.inspect_workflow_schedule_control(
                    job_id, workflow_id)
            assert exc.value.status_code == 404
            with pytest.raises(ScheduleControlError) as exc:
                scheduler.pause_workflow_schedule(
                    job_id, workflow_id, expected_scope=None)
            assert exc.value.status_code == 404
        for job_id in ("system_sales_ingestion", "job_wf-callback_1",
                       one_shot, unscoped, "job_wf-legacy_none"):
            assert scheduler.scheduler.get_job(job_id) is not None
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_futureless_resume_is_refused_without_deletion(
        tmp_path, monkeypatch):
    user = _user()
    scheduler = _make_scheduler(tmp_path / "futureless.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        job_id = "job_wf-futureless_1"
        trigger = CronTrigger(
            year=2000, month=1, day=1, hour=0, minute=0,
            timezone=timezone.utc)
        scheduler.scheduler.add_job(
            WorkflowScheduler._execute_job, trigger,
            args=["wf-futureless", _scoped_input(user), False],
            id=job_id, replace_existing=True)
        assert scheduler.scheduler.get_job(job_id) is not None
        assert scheduler.scheduler.get_job(job_id).next_run_time is None
        await _fake_admission(monkeypatch, critical=False)

        with pytest.raises(HTTPException) as exc:
            await endpoints.resume_workflow_schedule(
                "wf-futureless", job_id, user, None)
        assert exc.value.status_code == 409
        remaining = scheduler.scheduler.get_job(job_id)
        assert remaining is not None
        assert remaining.next_run_time is None
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_resume_rechecks_captured_authorized_critical_permission(
        tmp_path, monkeypatch):
    user = _user()
    scheduler = _make_scheduler(tmp_path / "critical.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        job_id = _interval_job(
            scheduler, "wf-critical", user, authorized=True)
        paused = await endpoints.pause_workflow_schedule(
            "wf-critical", job_id, user)
        assert paused["state"] == "paused"

        await _fake_admission(monkeypatch, critical=True)
        monkeypatch.setattr(
            endpoints.RBACService, "check_permission",
            lambda actor, permission: False)
        with pytest.raises(HTTPException) as exc:
            await endpoints.resume_workflow_schedule(
                "wf-critical", job_id, user, None)
        assert exc.value.status_code == 403
        assert scheduler.scheduler.get_job(job_id).next_run_time is None
        assert scheduler.scheduler.get_job(job_id) is not None
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_resume_refuses_critical_when_persisted_authorized_is_false(
        tmp_path, monkeypatch):
    user = _user()
    scheduler = _make_scheduler(tmp_path / "critical-unauthorized.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        job_id = _interval_job(
            scheduler, "wf-critical-unauthorized", user, authorized=False)
        paused = await endpoints.pause_workflow_schedule(
            "wf-critical-unauthorized", job_id, user)
        assert paused["state"] == "paused"

        await _fake_admission(monkeypatch, critical=True)
        monkeypatch.setattr(
            endpoints.RBACService, "check_permission",
            lambda actor, permission: True)
        with pytest.raises(HTTPException) as exc:
            await endpoints.resume_workflow_schedule(
                "wf-critical-unauthorized", job_id, user, None)
        assert exc.value.status_code == 409
        assert "reschedule" in str(exc.value.detail).lower()
        remaining = scheduler.scheduler.get_job(job_id)
        assert remaining is not None
        assert remaining.next_run_time is None
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_resume_admission_failure_leaves_job_paused(
        tmp_path, monkeypatch):
    user = _user()
    scheduler = _make_scheduler(tmp_path / "admission.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        job_id = _interval_job(scheduler, "wf-denied", user)
        await endpoints.pause_workflow_schedule("wf-denied", job_id, user)

        async def deny(workflow_id, schedule_config, user, db):
            raise HTTPException(status_code=403, detail="denied")

        monkeypatch.setattr(endpoints, "_admit_workflow_schedule", deny)
        with pytest.raises(HTTPException) as exc:
            await endpoints.resume_workflow_schedule(
                "wf-denied", job_id, user, None)
        assert exc.value.status_code == 403
        remaining = scheduler.scheduler.get_job(job_id)
        assert remaining is not None and remaining.next_run_time is None
    finally:
        scheduler.shutdown()


def test_unstarted_scheduler_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(
        WorkflowScheduler, "_execute_job", staticmethod(_counted_fire))
    monkeypatch.setattr(
        scheduler_module, "require_scheduler_store_ready", lambda: None)
    scheduler = WorkflowScheduler(db_url=f"sqlite:///{tmp_path / 'stopped.db'}")
    with pytest.raises(ScheduleControlError) as exc:
        scheduler.get_workflow_schedule("job_missing", "wf-stopped")
    assert exc.value.status_code == 503


def _weekly_workflow(workflow_id: str = "wf-weekly"):
    return {
        "id": workflow_id,
        "name": "Weekly review",
        "description": "",
        "version": "1",
        "nodes": [],
        "connections": [],
        "triggers": [],
        "enabled": True,
    }


def _weekly_trigger(**overrides):
    trigger = {
        "day_of_week": 0,
        "hour": 9,
        "minute": 0,
        "timezone": "America/Toronto",
    }
    trigger.update(overrides)
    return trigger


def _wire_weekly_workflow(monkeypatch, workflow):
    async def admit(workflow_id, schedule_config, user, db):
        return {"workflow": workflow, "critical": False}

    monkeypatch.setattr(endpoints, "_admit_workflow_schedule", admit)
    monkeypatch.setattr(
        endpoints,
        "_find_visible_workflow",
        lambda workflow_id, user: workflow
        if workflow_id == workflow["id"] else None,
    )
    monkeypatch.setattr(
        endpoints.RBACService, "check_permission",
        lambda actor, permission: True,
    )


async def _post_weekly(workflow, user, *, revision=None, trigger=None):
    body = {
        "trigger_type": "cron",
        "trigger_config": (
            trigger if trigger is not None else _weekly_trigger()),
        "expected_revision": (
            revision if revision is not None
            else endpoints._workflow_revision(workflow)),
    }
    return await endpoints.schedule_workflow(
        workflow["id"], body, user, None)


@pytest.mark.asyncio
async def test_weekly_schedule_reuses_job_after_restart(tmp_path, monkeypatch):
    db_path = tmp_path / "weekly-restart.db"
    user = _user()
    workflow = _weekly_workflow("wf-weekly-restart")
    _wire_weekly_workflow(monkeypatch, workflow)

    first = _make_scheduler(db_path, monkeypatch)
    _wire_endpoints(monkeypatch, first)
    try:
        created = await _post_weekly(workflow, user)
        job_id = created["job_id"]
        assert first.scheduler.get_job(job_id) is not None
    finally:
        first.shutdown()

    second = _make_scheduler(db_path, monkeypatch)
    _wire_endpoints(monkeypatch, second)
    try:
        replayed = await _post_weekly(workflow, user)
        assert replayed["job_id"] == job_id
        assert [job.id for job in second.scheduler.get_jobs()] == [job_id]
        assert await endpoints.get_workflow_weekly_match(
            workflow["id"], 0, 9, 0, "America/Toronto", user,
        ) == {"job_id": job_id}
    finally:
        second.shutdown()


@pytest.mark.asyncio
async def test_weekly_conflict_preserves_paused_job(tmp_path, monkeypatch):
    user = _user()
    workflow = _weekly_workflow("wf-weekly-pause")
    _wire_weekly_workflow(monkeypatch, workflow)
    scheduler = _make_scheduler(tmp_path / "weekly-pause.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        created = await _post_weekly(workflow, user)
        job_id = created["job_id"]
        paused = await endpoints.pause_workflow_schedule(
            workflow["id"], job_id, user)
        assert paused["state"] == "paused"

        replayed = await _post_weekly(workflow, user)
        assert replayed["job_id"] == job_id
        job = scheduler.scheduler.get_job(job_id)
        assert job is not None and job.next_run_time is None
        assert len(scheduler.scheduler.get_jobs()) == 1
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_weekly_schedule_rejects_missing_or_changed_revision(
        tmp_path, monkeypatch):
    user = _user()
    workflow = _weekly_workflow("wf-weekly-revision")
    _wire_weekly_workflow(monkeypatch, workflow)
    scheduler = _make_scheduler(tmp_path / "weekly-revision.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        stale_revision = endpoints._workflow_revision(workflow)
        workflow["name"] = "Changed weekly review"
        with pytest.raises(HTTPException) as exc:
            await _post_weekly(workflow, user, revision=stale_revision)
        assert exc.value.status_code == 409

        body = {
            "trigger_type": "cron",
            "trigger_config": _weekly_trigger(),
            "expected_revision": None,
        }
        with pytest.raises(HTTPException) as exc:
            await endpoints.schedule_workflow(
                workflow["id"], body, user, None)
        assert exc.value.status_code == 409
        assert scheduler.scheduler.get_jobs() == []
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_weekly_match_requires_exact_current_scope(tmp_path, monkeypatch):
    owner = _user()
    other = _user(user_id="u2")
    workflow = _weekly_workflow("wf-weekly-scope")
    _wire_weekly_workflow(monkeypatch, workflow)
    scheduler = _make_scheduler(tmp_path / "weekly-scope.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        created = await _post_weekly(workflow, owner)
        job_id = created["job_id"]
        assert await endpoints.get_workflow_weekly_match(
            workflow["id"], 0, 9, 0, "America/Toronto", owner,
        ) == {"job_id": job_id}
        assert await endpoints.get_workflow_weekly_match(
            workflow["id"], 0, 9, 0, "America/Toronto", other,
        ) == {"job_id": None}
        assert await endpoints.get_workflow_weekly_match(
            workflow["id"], 0, 10, 0, "America/Toronto", owner,
        ) == {"job_id": None}
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_weekly_reuse_of_unauthorized_job_for_critical_workflow_conflicts(
        tmp_path, monkeypatch):
    user = _user()
    workflow = _weekly_workflow("wf-weekly-critical-reuse")
    scheduler = _make_scheduler(tmp_path / "weekly-critical.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    manage = {"granted": False}

    async def admit(workflow_id, schedule_config, user, db):
        return {"workflow": workflow, "critical": True}

    monkeypatch.setattr(endpoints, "_admit_workflow_schedule", admit)
    monkeypatch.setattr(
        endpoints, "_find_visible_workflow",
        lambda workflow_id, user: workflow
        if workflow_id == workflow["id"] else None,
    )

    def check_permission(actor, permission):
        if permission == endpoints.Permission.WORKFLOW_MANAGE:
            return manage["granted"]
        return True

    monkeypatch.setattr(
        endpoints.RBACService, "check_permission", check_permission)
    try:
        created = await _post_weekly(workflow, user)
        job_id = created["job_id"]
        assert scheduler.scheduler.get_job(job_id).args[2] is False
        paused = await endpoints.pause_workflow_schedule(
            workflow["id"], job_id, user)
        assert paused["state"] == "paused"

        # The caller now has WORKFLOW_MANAGE, but reusing the job created
        # without that authority would still never run this critical workflow.
        manage["granted"] = True
        with pytest.raises(HTTPException) as exc:
            await _post_weekly(workflow, user)
        assert exc.value.status_code == 409
        detail = str(exc.value.detail)
        assert "WORKFLOW_MANAGE" in detail
        assert "reschedule" in detail.lower()

        assert len(scheduler.scheduler.get_jobs()) == 1
        remaining = scheduler.scheduler.get_job(job_id)
        assert remaining is not None
        assert remaining.next_run_time is None
        assert remaining.args[2] is False
        assert await endpoints.get_workflow_schedule_state(
            workflow["id"], job_id, user) == paused
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("template_source", ["db", "file"])
async def test_weekly_template_path_create_controls_and_match(
        tmp_path, monkeypatch, template_source):
    user = _user()
    workflow_id = f"wf-weekly-{template_source}-template"
    template = {
        "id": workflow_id,
        "name": f"{template_source} weekly template",
        "description": "",
        "version": "1",
        "steps": [{
            "id": "step-1",
            "type": "action",
            "service": "goal_management",
            "action": "create_goal",
            "parameters": {
                "title": "Weekly review",
                "target_date": "2027-01-08",
            },
        }],
    }
    if template_source == "db":
        template["_template_catalog"] = True

    scheduler = _make_scheduler(
        tmp_path / f"weekly-{template_source}-template.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    db_token = object()
    loaded = []
    admitted = []

    def load_template(workflow_id_arg, user_arg=None, db_arg=None):
        if workflow_id_arg != workflow_id:
            return None
        loaded.append((workflow_id_arg, user_arg, db_arg))
        return template

    async def admit(workflow_id_arg, schedule_config, user_arg, db_arg):
        admitted.append((workflow_id_arg, schedule_config))
        resolved = endpoints._resolve_visible_workflow_for_schedule(
            workflow_id_arg, user_arg, db_arg)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Workflow not found")
        return {"workflow": resolved, "critical": False}

    monkeypatch.setattr(
        endpoints, "_find_visible_workflow",
        lambda workflow_id_arg, user_arg: None,
    )
    monkeypatch.setattr(
        endpoints, "_load_template_definition", load_template)
    monkeypatch.setattr(endpoints, "_admit_workflow_schedule", admit)
    monkeypatch.setattr(
        endpoints.RBACService, "check_permission",
        lambda actor, permission: True,
    )
    try:
        created = await _post_weekly(template, user)
        job_id = created["job_id"]
        assert scheduler.scheduler.get_job(job_id) is not None
        assert admitted

        paused = await endpoints.pause_workflow_schedule(
            workflow_id, job_id, user)
        assert paused["state"] == "paused"
        assert await endpoints.get_workflow_schedule_state(
            workflow_id, job_id, user) == paused

        # weekly-match resolves the same template while staying read-only:
        # it neither runs admission nor changes the paused job.
        admission_calls = len(admitted)
        load_calls = len(loaded)
        assert await endpoints.get_workflow_weekly_match(
            workflow_id, 0, 9, 0, "America/Toronto", user, db_token,
        ) == {"job_id": job_id}
        assert len(admitted) == admission_calls
        assert len(loaded) == load_calls + 1
        assert loaded[-1] == (workflow_id, user, db_token)
        remaining = scheduler.scheduler.get_job(job_id)
        assert remaining is not None and remaining.next_run_time is None
        assert len(scheduler.scheduler.get_jobs()) == 1

        resumed = await endpoints.resume_workflow_schedule(
            workflow_id, job_id, user, db_token)
        assert resumed["job_id"] == job_id
        assert resumed["state"] == "active"
        assert resumed["next_run_time"] is not None
        assert await endpoints.get_workflow_schedule_state(
            workflow_id, job_id, user) == resumed
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_weekly_match_missing_template_remains_not_found(
        tmp_path, monkeypatch):
    user = _user()
    scheduler = _make_scheduler(tmp_path / "weekly-missing-template.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    monkeypatch.setattr(
        endpoints, "_find_visible_workflow",
        lambda workflow_id, user: None,
    )
    monkeypatch.setattr(
        endpoints, "_load_template_definition",
        lambda workflow_id, user=None, db=None: None,
    )
    try:
        with pytest.raises(HTTPException) as exc:
            await endpoints.get_workflow_weekly_match(
                "wf-missing-template", 0, 9, 0, "America/Toronto", user,
                None,
            )
        assert exc.value.status_code == 404
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_weekly_list_scoped_verified_and_hides_details(
        tmp_path, monkeypatch):
    owner = _user()
    workflow = _weekly_workflow("wf-weekly-list")
    _wire_weekly_workflow(monkeypatch, workflow)
    scheduler = _make_scheduler(tmp_path / "weekly-list.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        first = await _post_weekly(
            workflow, owner, trigger=_weekly_trigger(hour=9))
        second = await _post_weekly(
            workflow, owner, trigger=_weekly_trigger(hour=10))
        await endpoints.pause_workflow_schedule(
            workflow["id"], second["job_id"], owner)

        owner_scope = endpoints._caller_frozen_scope(owner)
        other_scope_cases = [
            (_user(user_id="u2"), 11),
            (_user(tenant_id="t2"), 12),
            (_user(workspace_id="w2"), 13),
        ]
        other_scope_jobs = [
            scheduler.schedule_weekly_workflow(
                workflow["id"], _weekly_trigger(hour=hour),
                endpoints._caller_frozen_scope(stranger))
            for stranger, hour in other_scope_cases
        ]
        scheduler.schedule_weekly_workflow(
            "wf-weekly-list-other", _weekly_trigger(hour=14), owner_scope)
        _interval_job(scheduler, workflow["id"], owner)
        scheduler.schedule_workflow(
            workflow["id"], "cron", {"cron_expr": "0 9 * * 0"},
            input_data=_scoped_input(owner))

        # Revalidate on read: extra input keys, a non-deterministic trigger
        # under a deterministic ID, and a non-workflow callback are excluded.
        extra_input = await _post_weekly(
            workflow, owner, trigger=_weekly_trigger(hour=15))
        scheduler.scheduler.modify_job(
            extra_input["job_id"],
            args=[
                workflow["id"],
                {**_scoped_input(owner), "message": "extra"},
                False,
            ],
        )
        changed_trigger = await _post_weekly(
            workflow, owner, trigger=_weekly_trigger(hour=16))
        scheduler.scheduler.modify_job(
            changed_trigger["job_id"],
            trigger=CronTrigger(
                day_of_week=0, hour=17, minute=0,
                timezone="America/Toronto"),
        )
        from ai.workflow_scheduler import weekly_schedule_job_id

        fake_trigger = _weekly_trigger(hour=18)
        fake_id = weekly_schedule_job_id(
            owner_scope, workflow["id"], fake_trigger)
        scheduler.scheduler.add_job(
            _other_fire,
            CronTrigger(
                day_of_week=0, hour=18, minute=0,
                timezone="America/Toronto"),
            args=[workflow["id"], _scoped_input(owner), False],
            id=fake_id,
            replace_existing=True,
        )

        listed = await endpoints.list_workflow_weekly_schedules(
            workflow["id"], owner, None)
        assert listed == {
            "schedules": [
                {
                    "job_id": first["job_id"],
                    "day_of_week": 0,
                    "hour": 9,
                    "minute": 0,
                    "timezone": "America/Toronto",
                },
                {
                    "job_id": second["job_id"],
                    "day_of_week": 0,
                    "hour": 10,
                    "minute": 0,
                    "timezone": "America/Toronto",
                },
            ],
            "truncated": False,
        }
        for item in listed["schedules"]:
            assert type(item["day_of_week"]) is int
            assert type(item["hour"]) is int
            assert type(item["minute"]) is int
        # Other exact-scope actors see only their own seeded schedule, never
        # any of the owner's schedules.
        owner_job_ids = {first["job_id"], second["job_id"]}
        for (stranger, hour), own_job_id in zip(
            other_scope_cases, other_scope_jobs,
        ):
            stranger_listed = await endpoints.list_workflow_weekly_schedules(
                workflow["id"], stranger, None)
            assert stranger_listed == {
                "schedules": [{
                    "job_id": own_job_id,
                    "day_of_week": 0,
                    "hour": hour,
                    "minute": 0,
                    "timezone": "America/Toronto",
                }],
                "truncated": False,
            }
            assert owner_job_ids.isdisjoint(
                item["job_id"] for item in stranger_listed["schedules"])
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_weekly_list_caps_at_twenty_and_reports_truncation(
        tmp_path, monkeypatch):
    owner = _user()
    workflow = _weekly_workflow("wf-weekly-list-cap")
    _wire_weekly_workflow(monkeypatch, workflow)
    scheduler = _make_scheduler(tmp_path / "weekly-list-cap.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        job_ids = []
        for minute in range(21):
            created = await _post_weekly(
                workflow, owner, trigger=_weekly_trigger(minute=minute))
            job_ids.append(created["job_id"])

        listed = await endpoints.list_workflow_weekly_schedules(
            workflow["id"], owner, None)
        assert listed["truncated"] is True
        assert len(listed["schedules"]) == 20
        assert [item["minute"] for item in listed["schedules"]] == list(
            range(20))
        assert {item["job_id"] for item in listed["schedules"]} == set(
            job_ids[:20])
        for item in listed["schedules"]:
            assert set(item) == {
                "job_id", "day_of_week", "hour", "minute", "timezone"}
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_weekly_list_fails_closed_and_requires_visible_workflow(
        tmp_path, monkeypatch):
    owner = _user()
    workflow = _weekly_workflow("wf-weekly-list-unavailable")
    _wire_weekly_workflow(monkeypatch, workflow)
    scheduler = _make_scheduler(tmp_path / "weekly-list-unavailable.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        await _post_weekly(workflow, owner)

        def unavailable():
            raise endpoints.SchedulerStoreUnavailable(
                "scheduler store unavailable")

        monkeypatch.setattr(
            scheduler_module, "require_scheduler_store_ready", unavailable)
        with pytest.raises(HTTPException) as exc:
            await endpoints.list_workflow_weekly_schedules(
                workflow["id"], owner, None)
        assert exc.value.status_code == 503
        assert exc.value.detail == "Scheduler store unavailable"

        monkeypatch.setattr(
            scheduler_module, "require_scheduler_store_ready", lambda: None)
        monkeypatch.setattr(
            endpoints, "_find_visible_workflow",
            lambda workflow_id, user: None)
        monkeypatch.setattr(
            endpoints, "_load_template_definition",
            lambda workflow_id, user=None, db=None: None)
        with pytest.raises(HTTPException) as exc:
            await endpoints.list_workflow_weekly_schedules(
                workflow["id"], owner, None)
        assert exc.value.status_code == 404
    finally:
        scheduler.shutdown()


def _wire_history_db(monkeypatch, tmp_path):
    from contextlib import contextmanager
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from core import database as core_database
    from core.models import AuditLog

    engine = create_engine(f"sqlite:///{tmp_path / 'audit.db'}")
    AuditLog.__table__.create(engine, checkfirst=True)
    sessions = sessionmaker(bind=engine)

    @contextmanager
    def get_session():
        session = sessions()
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr(core_database, "get_db_session", get_session)
    return get_session


@pytest.mark.asyncio
async def test_schedule_history_scoped_and_ordered(tmp_path, monkeypatch):
    _wire_history_db(monkeypatch, tmp_path)
    user = _user()
    workflow = _weekly_workflow("wf-history-scope")
    _wire_weekly_workflow(monkeypatch, workflow)
    scheduler = _make_scheduler(tmp_path / "history-scope.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    try:
        created = await _post_weekly(workflow, user)
        job_id = created["job_id"]
        assert "history_unavailable" not in created
        await endpoints.pause_workflow_schedule(workflow["id"], job_id, user)
        await endpoints.resume_workflow_schedule(
            workflow["id"], job_id, user, None)
        history = await endpoints.get_workflow_schedule_history(
            workflow["id"], job_id, user)
        assert [event["action"] for event in history["events"]] == [
            "resumed", "paused", "created"]
        assert history["truncated"] is False
        for event in history["events"]:
            assert event["actor_id"] == "u1"
            assert datetime.fromisoformat(event["at"]).utcoffset() == timedelta(0)

        from core.workflow_schedule_history import record_schedule_change
        record_schedule_change(
            tenant_id="t9", workspace_id="w1", actor_id="u1",
            workflow_id=workflow["id"], job_id=job_id, action="paused")
        record_schedule_change(
            tenant_id="t1", workspace_id="w1", actor_id="u9",
            workflow_id=workflow["id"], job_id=job_id, action="paused")
        record_schedule_change(
            tenant_id="t1", workspace_id="w1", actor_id="u1",
            workflow_id="wf-other", job_id=job_id, action="paused")
        assert await endpoints.get_workflow_schedule_history(
            workflow["id"], job_id, user) == history

        for stranger in (
            _user(user_id="u2"), _user(tenant_id="t2"),
            _user(workspace_id="w2"),
        ):
            with pytest.raises(HTTPException) as exc:
                await endpoints.get_workflow_schedule_history(
                    workflow["id"], job_id, stranger)
            assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await endpoints.get_workflow_schedule_history(
                "wf-other", job_id, user)
        assert exc.value.status_code == 404
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_schedule_history_deduplicates_reuse_noop_and_restart(
        tmp_path, monkeypatch):
    _wire_history_db(monkeypatch, tmp_path)
    user = _user()
    workflow = _weekly_workflow("wf-history-duplicate")
    _wire_weekly_workflow(monkeypatch, workflow)
    db_path = tmp_path / "history-duplicate.db"
    first = _make_scheduler(db_path, monkeypatch)
    _wire_endpoints(monkeypatch, first)
    try:
        created = await _post_weekly(workflow, user)
        job_id = created["job_id"]
        assert (await _post_weekly(workflow, user))["job_id"] == job_id
        await endpoints.pause_workflow_schedule(workflow["id"], job_id, user)
        await endpoints.pause_workflow_schedule(workflow["id"], job_id, user)
    finally:
        first.shutdown()

    second = _make_scheduler(db_path, monkeypatch)
    _wire_endpoints(monkeypatch, second)
    try:
        assert (await _post_weekly(workflow, user))["job_id"] == job_id
        await endpoints.resume_workflow_schedule(
            workflow["id"], job_id, user, None)
        await endpoints.resume_workflow_schedule(
            workflow["id"], job_id, user, None)
        history = await endpoints.get_workflow_schedule_history(
            workflow["id"], job_id, user)
        assert [event["action"] for event in history["events"]] == [
            "resumed", "paused", "created"]
    finally:
        second.shutdown()


@pytest.mark.asyncio
async def test_schedule_history_storage_failure_is_surfaced(
        tmp_path, monkeypatch):
    get_session = _wire_history_db(monkeypatch, tmp_path)
    user = _user()
    workflow = _weekly_workflow("wf-history-failure")
    _wire_weekly_workflow(monkeypatch, workflow)
    scheduler = _make_scheduler(tmp_path / "history-failure.db", monkeypatch)
    _wire_endpoints(monkeypatch, scheduler)
    from core import database as core_database

    def broken_session():
        raise RuntimeError("audit store unavailable")

    try:
        created = await _post_weekly(workflow, user)
        job_id = created["job_id"]
        monkeypatch.setattr(core_database, "get_db_session", broken_session)

        paused = await endpoints.pause_workflow_schedule(
            workflow["id"], job_id, user)
        assert paused["state"] == "paused"
        assert paused["history_unavailable"] is True
        assert scheduler.scheduler.get_job(job_id).next_run_time is None
        with pytest.raises(HTTPException) as exc:
            await endpoints.get_workflow_schedule_history(
                workflow["id"], job_id, user)
        assert exc.value.status_code == 503
        assert "history_unavailable" in str(exc.value.detail)

        monkeypatch.setattr(core_database, "get_db_session", get_session)
        resumed = await endpoints.resume_workflow_schedule(
            workflow["id"], job_id, user, None)
        assert resumed["state"] == "active"
        assert "history_unavailable" not in resumed
        history = await endpoints.get_workflow_schedule_history(
            workflow["id"], job_id, user)
        assert [event["action"] for event in history["events"]] == [
            "resumed", "created"]
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_schedule_history_gap_persists_across_recovery_restart_and_scope(
        tmp_path, monkeypatch):
    get_session = _wire_history_db(monkeypatch, tmp_path)
    user = _user()
    workflow = _weekly_workflow("wf-history-gap")
    _wire_weekly_workflow(monkeypatch, workflow)
    db_path = tmp_path / "history-gap.db"
    first = _make_scheduler(db_path, monkeypatch)
    _wire_endpoints(monkeypatch, first)
    from core import database as core_database

    def broken_session():
        raise RuntimeError("audit store unavailable")

    try:
        created = await _post_weekly(workflow, user)
        job_id = created["job_id"]
        original = first.scheduler.get_job(job_id)
        original_args = tuple(original.args)
        original_trigger = str(original.trigger)
        original_kwargs = dict(original.kwargs)
        base_status = await endpoints.get_workflow_schedule_state(
            workflow["id"], job_id, user)
        assert "history_unavailable" not in base_status

        monkeypatch.setattr(core_database, "get_db_session", broken_session)
        paused = await endpoints.pause_workflow_schedule(
            workflow["id"], job_id, user)
        assert paused["state"] == "paused"
        assert paused["history_unavailable"] is True
        marked = first.scheduler.get_job(job_id)
        assert marked is not None
        assert tuple(marked.args) == original_args
        assert marked.kwargs == {
            **original_kwargs, "_history_incomplete": True}
        assert str(marked.trigger) == original_trigger
        assert marked.next_run_time is None
        paused_status = await endpoints.get_workflow_schedule_state(
            workflow["id"], job_id, user)
        assert paused_status == {
            "job_id": job_id,
            "workflow_id": workflow["id"],
            "state": "paused",
            "next_run_time": None,
            "history_unavailable": True,
        }

        for stranger in (
            _user(user_id="u2"), _user(tenant_id="t2"),
            _user(workspace_id="w2"),
        ):
            with pytest.raises(HTTPException) as exc:
                await endpoints.get_workflow_schedule_state(
                    workflow["id"], job_id, stranger)
            assert exc.value.status_code == 404

        duplicate_pause = await endpoints.pause_workflow_schedule(
            workflow["id"], job_id, user)
        assert duplicate_pause == {
            "job_id": job_id,
            "workflow_id": workflow["id"],
            "state": "paused",
            "next_run_time": None,
        }
        after_noop = first.scheduler.get_job(job_id)
        assert tuple(after_noop.args) == original_args
        assert after_noop.kwargs == {
            **original_kwargs, "_history_incomplete": True}
        assert after_noop.next_run_time is None
        assert await endpoints.get_workflow_schedule_state(
            workflow["id"], job_id, user) == paused_status

        monkeypatch.setattr(core_database, "get_db_session", get_session)
        resumed = await endpoints.resume_workflow_schedule(
            workflow["id"], job_id, user, None)
        assert resumed["state"] == "active"
        assert "history_unavailable" not in resumed
        active = first.scheduler.get_job(job_id)
        assert tuple(active.args) == original_args
        assert active.kwargs == {
            **original_kwargs, "_history_incomplete": True}
        assert str(active.trigger) == original_trigger
        assert active.next_run_time.isoformat() == resumed["next_run_time"]
        active_status = await endpoints.get_workflow_schedule_state(
            workflow["id"], job_id, user)
        assert active_status == {**resumed, "history_unavailable": True}
        assert await endpoints.resume_workflow_schedule(
            workflow["id"], job_id, user, None) == resumed
        assert await endpoints.get_workflow_schedule_state(
            workflow["id"], job_id, user) == active_status
    finally:
        first.shutdown()

    second = _make_scheduler(db_path, monkeypatch)
    _wire_endpoints(monkeypatch, second)
    try:
        restored = second.scheduler.get_job(job_id)
        assert restored is not None
        assert tuple(restored.args) == original_args
        assert restored.kwargs == {
            **original_kwargs, "_history_incomplete": True}
        assert str(restored.trigger) == original_trigger
        replayed = await _post_weekly(workflow, user)
        assert replayed["job_id"] == job_id
        assert "history_unavailable" not in replayed
        assert await endpoints.get_workflow_schedule_state(
            workflow["id"], job_id, user) == active_status
        with pytest.raises(HTTPException) as exc:
            await endpoints.get_workflow_schedule_state(
                workflow["id"], job_id, _user(user_id="u2"))
        assert exc.value.status_code == 404
        history = await endpoints.get_workflow_schedule_history(
            workflow["id"], job_id, user)
        assert [event["action"] for event in history["events"]] == [
            "resumed", "created"]
    finally:
        second.shutdown()
