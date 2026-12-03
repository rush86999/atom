"""Opt-in admitted action-decision measurement; never a timing acceptance gate.

Explicit invocation only (outside backend/tests discovery). The existing route
fixture controls authentication, model/memory transport and OUTER preflight.
The TIMED action verifier, current SQL scope, policy and budget body stay real.
"""
from pathlib import Path
import datetime
import json
import math
import os
import platform
import socket
import subprocess
import time

import pytest

assert os.environ.get("ATOM_RUN_GOVERNANCE_MEASUREMENT") == "1", "Explicit measurement opt-in required"
assert os.environ.get("TESTING") == "1", "Scratch-only measurement"
assert os.environ.get("PYTHON_DOTENV_DISABLED") == "1"
import tempfile
SCRATCH = Path(os.environ["ATOM_GOVERNANCE_MEASUREMENT_SCRATCH"]).resolve()
TEMP = Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir())).resolve()
assert SCRATCH.is_relative_to(TEMP) and SCRATCH != TEMP
assert SCRATCH.name.startswith("admitted-governance-")
assert os.environ["DATABASE_URL"] == f"sqlite:///{SCRATCH / 'startup.db'}"
for storage_env in ("ATOM_DATA_DIR", "ATOM_LANCEDB_PATH", "ATOM_OFFICE_DIR"):
    assert Path(os.environ[storage_env]).resolve().is_relative_to(SCRATCH)
assert os.environ["LANCEDB_URI"] == os.environ["ATOM_LANCEDB_PATH"]
import tests.controlled_network_guard as transport_guard
assert socket.socket.connect is transport_guard._connect
import core.models_registration  # register the existing graph before fixture DDL
from tests.test_agent_run_outcome_join_contract import real_env, _run


def _percentile(values, p):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * p / 100) - 1)]


def test_admitted_action_decision_measurement(real_env, monkeypatch, tmp_path):
    from sqlalchemy import event
    from core.models import AgentRegistry, AgentJob, AgentExecution, TenantSetting, TokenUsage, User, ActionAutonomyRule
    from core.agent_governance_service import AgentGovernanceService
    from core.governance_tier import admitted_action_tier
    from core.task_classification import build_unknown_task_profile
    from core.autonomy_policy import create_never_rule
    from core.react_models import ReActStep

    assert Path(real_env.engine.url.database).resolve().is_relative_to(SCRATCH)
    samples = int(os.environ.get("ATOM_GOVERNANCE_MEASUREMENT_SAMPLES", "300"))
    assert 10 <= samples <= 1000
    output = Path(os.environ["ATOM_GOVERNANCE_MEASUREMENT_OUTPUT"])
    assert not output.exists()
    output.parent.mkdir(parents=True, exist_ok=True)
    with real_env.SessionLocal() as db:
        db.get(AgentRegistry, "a1").status = "autonomous"
        db.add(TenantSetting(tenant_id="t1", setting_key="billing", setting_value=json.dumps({
            "budget_limit_usd": 100.0, "enforcement": {"mode": "hard_stop"}})))
        db.commit()
    counts = {}
    def sql_seen(conn, cursor, statement, parameters, context, executemany):
        # Retain operation COUNTS, never SQL parameters, credentials or row values.
        operation = statement.lstrip().split(None, 1)[0].upper()
        counts[operation] = counts.get(operation, 0) + 1
    event.listen(real_env.engine, "before_cursor_execute", sql_seen)
    root = Path(__file__).resolve().parents[2]
    source = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    cpu = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                if line.startswith("model name")), "unreported") if Path("/proc/cpuinfo").exists() else platform.processor()
    result = {"schema": "admitted-action-measurement-v1", "source_prefix": source[:12],
        "python": platform.python_version(), "platform": platform.platform(), "cpu": cpu,
        "logical_cpus": os.cpu_count(), "pid": os.getpid(), "samples_per_cohort": samples,
        "warmup_per_cohort": 20, "clock": vars(time.get_clock_info("perf_counter")),
        "percentile_method": "nearest-rank; raw nanoseconds; timer/instrumentation overhead not subtracted",
        "scope": "Real admitted per-action async service; scratch SQLite; fixture setup/auth/model/memory/outer preflight controlled",
        "excluded": ["whole admission/preflight latency", "HTTP latency", "model quality", "cold process/OS cache",
                     "recursion-chain workload", "production/tuned hardware", "universal P99 or throughput"],
        "cohorts": {}, "complete": False, "historical_27_microsecond_claim_verified": False}
    def persist(): output.write_text(json.dumps(result, indent=2) + "\n")
    persist()
    class ObservedGovernance(AgentGovernanceService):
        async def _check_budget_async(self, *args, **kwargs):
            budget = await super()._check_budget_async(*args, **kwargs)
            # Instrument the ORIGINAL result; never replace a decision or accept
            # its legacy allowed=True degradation as a measured real budget.
            assert budget.get("enforcement_mode") == "hard_stop", budget
            assert budget.get("budget_limit_usd") == 100.0, budget
            assert "current_spend_usd" in budget and "utilization_percent" in budget, budget
            self.budget_reads += 1
            return budget

    async def measured_reasoning(self, task_input, memory, history, context, **kwargs):
        assert context.get("job_id") and context.get("execution_id")
        profile = build_unknown_task_profile(user_id="member-1", reason="synthetic_measurement")
        with real_env.SessionLocal() as db:
            held_actor = db.get(User, "member-1")
            held_agent = db.get(AgentRegistry, "a1")
            assert admitted_action_tier(db, agent_id="a1", workspace_id="ws1", tenant_id="t1") == (True, "autonomous")
            gov = ObservedGovernance(db, workspace_id="ws1", tenant_id="t1")
            gov.budget_reads = 0
            for cohort in ["allow", "policy_review", "budget_refusal", "demoted", "actor_revoked", "agent_disabled"]:
                with real_env.SessionLocal() as peer:
                    peer.get(User, "member-1").is_active = True
                    agent = peer.get(AgentRegistry, "a1"); agent.enabled = True; agent.status = "running"
                    for row in peer.query(ActionAutonomyRule).all(): peer.delete(row)
                    for row in peer.query(TokenUsage).all(): peer.delete(row)
                    if cohort == "policy_review":
                        create_never_rule(peer, "member-1", name="Synthetic review policy",
                            match={"domain": ["finance"]}, tenant_id="t1", workspace_id="ws1")
                    elif cohort == "budget_refusal":
                        peer.add(TokenUsage(agent_id="a1", workspace_id="ws1", tenant_id="t1",
                            provider_id="synthetic_measurement", model_name="fixture", cost_usd=200.0,
                            pricing_status="priced", billed=True, total_tokens=1))
                    elif cohort == "demoted": agent.status = "student"
                    elif cohort == "actor_revoked": peer.get(User, "member-1").is_active = False
                    elif cohort == "agent_disabled": agent.enabled = False
                    peer.commit()
                async def decision():
                    value = await gov.can_perform_action_async("a1", "plan", task_profile=profile, never_clearance=context)
                    if cohort == "allow": assert value["allowed"] is True and value["requires_human_approval"] is False, value
                    elif cohort == "policy_review": assert value["requires_human_approval"] is True and value["never_autonomous"]["outcome"] == "review", value
                    elif cohort == "budget_refusal": assert value["allowed"] is False and value["status_code"] == "BUDGET_EXCEEDED", value
                    elif cohort == "demoted": assert value["allowed"] is False and value["agent_status"] == "student", value
                    else: assert value["allowed"] is False and value["status_code"] == "EXECUTION_AUTHORITY_CHANGED", value
                    return value
                first_start = time.perf_counter_ns(); await decision(); first_ns = time.perf_counter_ns() - first_start
                for _ in range(20): await decision()
                before = dict(counts); budget_before = gov.budget_reads; raw = []
                for _ in range(samples):
                    start = time.perf_counter_ns(); await decision(); raw.append(time.perf_counter_ns() - start)
                delta = {k: counts.get(k, 0) - before.get(k, 0) for k in set(before) | set(counts)}
                assert delta.get("SELECT", 0) >= samples, delta
                assert not any(delta.get(k, 0) for k in ("INSERT", "UPDATE", "DELETE", "CREATE", "DROP")), delta
                expected_budget = 0 if cohort in ("actor_revoked", "agent_disabled") else samples
                assert gov.budget_reads - budget_before == expected_budget
                result["cohorts"][cohort] = {"raw_ns": raw, "first_call_after_setup_ns": first_ns,
                    "p50_ns": _percentile(raw, 50), "p95_ns": _percentile(raw, 95), "p99_ns": _percentile(raw, 99),
                    "max_ns": max(raw), "sql_operation_counts": delta, "real_budget_reads": expected_budget,
                    "first_call_is_not_cold_process": True}
                persist()
            # Explicit fixture restoration outside timing; no claim about terminal
            # revocation handling is inferred from this measurement.
            with real_env.SessionLocal() as peer:
                peer.get(User, "member-1").is_active = True
                agent = peer.get(AgentRegistry, "a1"); agent.enabled = True; agent.status = "running"
                for row in peer.query(TokenUsage).all(): peer.delete(row)
                for row in peer.query(ActionAutonomyRule).all(): peer.delete(row)
                peer.commit()
            assert held_actor is not None and held_agent is not None
        return ReActStep(thought="Controlled measurement only", final_answer="Controlled action-decision measurement complete")

    monkeypatch.setattr("core.generic_agent.GenericAgent._react_step", measured_reasoning)
    response = _run(real_env, parameters={"sync": True, "task_input": "Measure synthetic action decisions"},
                    operation_id="admitted-measurement")
    assert response.status_code == 200, response.text
    assert len(result["cohorts"]) == 6
    with real_env.SessionLocal() as db:
        assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
    result["complete"] = True; persist()
