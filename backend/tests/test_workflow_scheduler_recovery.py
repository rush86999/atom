"""Scheduler persistence recovery — no duplicate effects across restart.

The approval/effect matrix already exists in
``test_workflow_hitl_resume_once.py``. This file covers the other half of the
public workflow/scheduling recovery boundary:

* a paused one-shot job survives a scheduler restart without firing;
* a cancelled one-shot job survives a restart without firing;
* a job that fired exactly once does not fire again after a restart.

The real ``WorkflowScheduler`` and its SQLAlchemy jobstore are used; only the
job callback is a harmless local counter (no workflow/network effect).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

import ai.workflow_scheduler as workflow_scheduler_module
from ai.workflow_scheduler import WorkflowScheduler


FIRED: list[str] = []


async def _counted_fire(workflow_id, input_data=None, authorized=False):
    """Harmless local callback used as the persisted scheduler job."""
    FIRED.append(str(workflow_id))


@pytest.fixture(autouse=True)
def _clear_fired():
    FIRED.clear()
    yield
    FIRED.clear()


def _make_scheduler(db_path, monkeypatch) -> WorkflowScheduler:
    monkeypatch.setattr(
        WorkflowScheduler, "_execute_job", staticmethod(_counted_fire))
    scheduler = WorkflowScheduler(db_url=f"sqlite:///{db_path}")
    # System pipeline imports are unrelated to this boundary and would add
    # their own jobs to the store.
    scheduler.reschedule_system_pipelines = lambda: None
    scheduler.start()
    return scheduler


def _date_config(seconds: float) -> dict:
    return {
        "trigger_type": "date",
        "trigger_config": {
            "run_date": datetime.now(timezone.utc) + timedelta(seconds=seconds)
        },
    }


class _DummyScheduler:
    """Capture add_job calls without touching a real jobstore."""

    def __init__(self):
        self.jobs = []

    def add_job(self, func, trigger=None, **kwargs):
        self.jobs.append({"func": func, "trigger": trigger, **kwargs})


def _make_dummy_scheduler(monkeypatch) -> WorkflowScheduler:
    monkeypatch.setattr(
        workflow_scheduler_module, "require_scheduler_store_ready", lambda: None)
    scheduler = WorkflowScheduler.__new__(WorkflowScheduler)
    scheduler.scheduler = _DummyScheduler()
    return scheduler


def test_cron_expr_schedules_with_real_crontab_trigger(monkeypatch):
    scheduler = _make_dummy_scheduler(monkeypatch)

    job_id = scheduler.schedule_workflow(
        "wf-cron", "cron", {"cron_expr": "  */5 * * * *  "})

    assert job_id
    assert len(scheduler.scheduler.jobs) == 1
    job = scheduler.scheduler.jobs[0]
    trigger = job["trigger"]
    assert isinstance(trigger, CronTrigger)
    # A fixed weekday makes the next slot deterministic from 10:02 -> 10:05.
    tz = trigger.timezone
    now = datetime(2025, 1, 6, 10, 2)  # Monday
    now = (tz.localize(now) if hasattr(tz, "localize")
           else now.replace(tzinfo=tz))
    next_fire = trigger.get_next_fire_time(None, now)
    assert next_fire == now.replace(hour=10, minute=5)
    assert job["args"] == ["wf-cron", None, False]


@pytest.mark.parametrize("config", [
    {"cron_expr": "not-a-cron"},
    {"cron_expr": "* * * * *", "minute": "0"},
    {"cron_expr": "   "},
])
def test_invalid_or_mixed_cron_config_adds_no_job(monkeypatch, config):
    scheduler = _make_dummy_scheduler(monkeypatch)

    with pytest.raises(ValueError):
        scheduler.schedule_workflow("wf-bad", "cron", config)

    assert scheduler.scheduler.jobs == []


def test_legacy_trigger_configs_and_job_args_are_preserved(monkeypatch):
    scheduler = _make_dummy_scheduler(monkeypatch)
    input_data = {"key": "value"}

    scheduler.schedule_workflow(
        "wf-field-cron", "cron", {"minute": "*/10"},
        input_data=input_data, authorized=True)
    scheduler.schedule_workflow(
        "wf-interval", "interval", {"minutes": 7},
        input_data=input_data, authorized=True)
    scheduler.schedule_workflow(
        "wf-date", "date",
        {"run_date": datetime.now(timezone.utc) + timedelta(hours=1)},
        input_data=input_data, authorized=True)

    cron_job, interval_job, date_job = scheduler.scheduler.jobs
    assert isinstance(cron_job["trigger"], CronTrigger)
    assert isinstance(interval_job["trigger"], IntervalTrigger)
    assert isinstance(date_job["trigger"], DateTrigger)
    for job, workflow_id in zip(
            (cron_job, interval_job, date_job),
            ("wf-field-cron", "wf-interval", "wf-date")):
        assert job["args"] == [workflow_id, input_data, True]


@pytest.mark.asyncio
async def test_paused_schedule_survives_restart_without_firing(
        tmp_path, monkeypatch):
    db_path = tmp_path / "paused-jobs.db"
    first = _make_scheduler(db_path, monkeypatch)
    job_id = first.schedule_workflow("wf-paused", **_date_config(0.3))
    first.scheduler.pause_job(job_id)
    first.shutdown()

    second = _make_scheduler(db_path, monkeypatch)
    try:
        await asyncio.sleep(0.7)
        assert FIRED == [], "paused job fired after scheduler restart"
        job = second.scheduler.get_job(job_id)
        assert job is not None, "paused job was lost across restart"
        assert job.next_run_time is None, "paused job became runnable again"
    finally:
        second.shutdown()


@pytest.mark.asyncio
async def test_cancelled_schedule_survives_restart_without_firing(
        tmp_path, monkeypatch):
    db_path = tmp_path / "cancelled-jobs.db"
    first = _make_scheduler(db_path, monkeypatch)
    job_id = first.schedule_workflow("wf-cancelled", **_date_config(0.3))
    first.remove_schedule(job_id)
    first.shutdown()

    second = _make_scheduler(db_path, monkeypatch)
    try:
        await asyncio.sleep(0.7)
        assert FIRED == [], "cancelled job fired after scheduler restart"
        assert second.scheduler.get_job(job_id) is None
    finally:
        second.shutdown()


@pytest.mark.asyncio
async def test_fired_once_schedule_does_not_duplicate_after_restart(
        tmp_path, monkeypatch):
    db_path = tmp_path / "fired-jobs.db"
    first = _make_scheduler(db_path, monkeypatch)
    first.schedule_workflow("wf-once", **_date_config(0.1))
    await asyncio.sleep(0.6)
    assert FIRED == ["wf-once"], "one-shot job did not fire exactly once"
    first.shutdown()

    second = _make_scheduler(db_path, monkeypatch)
    try:
        await asyncio.sleep(0.6)
        assert FIRED == ["wf-once"], (
            "fired one-shot job re-fired after scheduler restart")
    finally:
        second.shutdown()
