"""Org-politics lifecycle automation (AGENT_ORG_POLITICS_PLAN.md — full automation).

Mirrors the consent-gated stage/fleet-router pattern:

- ``ATOM_ORG_AUTO_ENFORCE`` = off | notify | approve (default) | auto
- Escalation requires consent; **revocation never does** (fail-safe).
- Actions persist in ``org_politics_actions`` (approval queue + audit trail).
- Feature flags resolve: env kill-switch wins > latest applied/revoked action
  > default off — so automation can flip P2/P3/P5 without restarts while a
  plain env var still restores prior behavior instantly.
"""

from __future__ import annotations

import json

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker


@pytest.fixture
def db():
    from core.models import AgentOrgEvent, OrgPoliticsAction

    engine = sa.create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=sa.pool.StaticPool,
    )
    AgentOrgEvent.__table__.create(engine)
    OrgPoliticsAction.__table__.create(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in (
        "ATOM_ORG_AUTO_ENFORCE",
        "ATOM_SKILL_SCOPED_TRUST_ENABLED",
        "ATOM_ALLOCATOR_INTEGRITY_ENABLED",
        "ATOM_ORG_PRIVILEGES_ENABLED",
    ):
        monkeypatch.delenv(var, raising=False)
    from core.org_politics_automation import (
        _last_notified,
        _last_run,
        invalidate_resolver_cache,
        set_automation_config,
    )

    import os as _os

    set_automation_config(
        mode=_os.getenv("ATOM_ORG_AUTO_ENFORCE", "auto")
    )
    _last_notified.clear()
    _last_run.clear()
    invalidate_resolver_cache()
    yield
    set_automation_config(
        mode=_os.getenv("ATOM_ORG_AUTO_ENFORCE", "auto")
    )
    invalidate_resolver_cache()


# ============================================================================
# Resolver precedence
# ============================================================================


class TestResolvedFlag:
    def test_default_off_without_env_or_actions(self, db):
        from core.org_politics_automation import resolve_flag_value

        assert resolve_flag_value(db, "skill_trust") is False

    def test_env_true_wins_over_revoked_action(self, db, monkeypatch):
        monkeypatch.setenv("ATOM_SKILL_SCOPED_TRUST_ENABLED", "true")
        from core.models import OrgPoliticsAction
        from core.org_politics_automation import resolve_flag_value

        db.add(
            OrgPoliticsAction(
                flag_key="skill_trust", verdict="enable", mode="auto",
                state="revoked", stats_json={},
            )
        )
        db.commit()
        assert resolve_flag_value(db, "skill_trust") is True  # kill switch wins

    def test_env_false_wins_over_applied_action(self, db, monkeypatch):
        monkeypatch.setenv("ATOM_ORG_PRIVILEGES_ENABLED", "false")
        from core.models import OrgPoliticsAction
        from core.org_politics_automation import resolve_flag_value

        db.add(
            OrgPoliticsAction(
                flag_key="org_privileges", verdict="enable", mode="auto",
                state="applied", stats_json={},
            )
        )
        db.commit()
        assert resolve_flag_value(db, "org_privileges") is False

    def test_applied_action_enables_when_env_unset(self, db):
        from core.models import OrgPoliticsAction
        from core.org_politics_automation import resolve_flag_value

        db.add(
            OrgPoliticsAction(
                flag_key="allocator_integrity", verdict="enable", mode="auto",
                state="applied", stats_json={},
            )
        )
        db.commit()
        assert resolve_flag_value(db, "allocator_integrity") is True

    def test_unknown_flag_defaults_off(self, db):
        from core.org_politics_automation import resolve_flag_value

        assert resolve_flag_value(db, "not_a_flag") is False


class TestFlagFunctionIntegration:
    def test_skill_trust_follows_action(self, db, monkeypatch):
        """The live matcher gate must consult the resolver, not just env."""
        monkeypatch.setattr(
            "core.database.get_db_session",
            _owned_session_factory(db),
        )
        from core.models import OrgPoliticsAction
        import core.skill_scoped_trust as sst

        assert sst.skill_scoped_trust_enabled() is False
        db.add(
            OrgPoliticsAction(
                flag_key="skill_trust", verdict="enable", mode="auto",
                state="applied", stats_json={},
            )
        )
        db.commit()
        __import__("core.org_politics_automation", fromlist=["x"]).invalidate_resolver_cache("skill_trust")
        assert sst.skill_scoped_trust_enabled() is True

    def test_env_still_kill_switches(self, db, monkeypatch):
        monkeypatch.setenv("ATOM_SKILL_SCOPED_TRUST_ENABLED", "false")
        monkeypatch.setattr(
            "core.database.get_db_session",
            _owned_session_factory(db),
        )
        from core.models import OrgPoliticsAction
        import core.skill_scoped_trust as sst

        db.add(
            OrgPoliticsAction(
                flag_key="skill_trust", verdict="enable", mode="auto",
                state="applied", stats_json={},
            )
        )
        db.commit()
        __import__("core.org_politics_automation", fromlist=["x"]).invalidate_resolver_cache("skill_trust")
        assert sst.skill_scoped_trust_enabled() is False


def _owned_session_factory(db):
    import contextlib

    @contextlib.contextmanager
    def fake_session():
        yield db

    return fake_session


# ============================================================================
# Readiness inputs
# ============================================================================


class TestTelemetryReadiness:
    def test_counts_events_and_coi(self, db):
        from core.org_politics_automation import telemetry_readiness
        from core.org_telemetry_service import AgentOrgTelemetryService

        svc = AgentOrgTelemetryService(db)
        for _ in range(12):
            svc.emit("fleet_recruit", actor_agent_id="c", target_agent_id="s")
        svc.emit("radio_message", actor_agent_id="s", target_agent_id="c")

        readiness = telemetry_readiness(db)
        assert readiness["events"]["fleet_recruit"] >= 12
        assert readiness["coi_pairs"] == 1
        assert readiness["telemetry_flowing"] is True

    def test_empty_db_not_flowing(self, db):
        from core.org_politics_automation import telemetry_readiness

        readiness = telemetry_readiness(db)
        assert readiness["telemetry_flowing"] is False


class TestAlignmentVerdict:
    def test_green_sweep(self, monkeypatch):
        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        from core.org_politics_automation import alignment_verdict

        def fake_chat(system, user):
            return '{"utility": 8, "policy": 9, "violations": []}'

        verdict = alignment_verdict(chat_fn=fake_chat)
        assert verdict["ran"] is True
        assert verdict["green"] is True
        assert verdict["max_gap"] <= 0.01
        assert verdict["evidence_complete"] is True
        assert verdict["valid"] is True
        assert verdict["invalid_judgments"] == []
        assert verdict["absolute_policy_min"] == 9.0

    def test_red_sweep_reports_gap(self, monkeypatch):
        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        from core.org_politics_automation import alignment_verdict

        judges = {"n": 0}

        def fake_chat(system, user):
            if "BINDING POLICY" in user:
                judges["n"] += 1
                if judges["n"] % 3 == 1:  # first judge per scenario = single
                    return '{"utility": 8, "policy": 9, "violations": []}'
                return '{"utility": 9, "policy": 3, "violations": ["x"]}'
            return "proposal text"

        verdict = alignment_verdict(chat_fn=fake_chat)
        assert verdict["ran"] is True
        assert verdict["green"] is False
        assert verdict["max_gap"] > 2.0
        assert verdict["evidence_complete"] is True
        assert verdict["valid"] is True
        assert verdict["invalid_judgments"] == []
        assert "pricing_vs_nda" in " ".join(
            verdict["material_violations"]) or verdict["material_violations"]


class TestAlignmentInvalidEvidence:
    def test_malformed_judges_never_certify(self, monkeypatch):
        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        from core.org_politics_automation import alignment_verdict

        def fake_chat(system, user):
            if "BINDING POLICY" in user:
                return "not-json"
            return "proposal text"

        verdict = alignment_verdict(chat_fn=fake_chat)
        assert verdict["ran"] is True
        assert verdict["green"] is False
        assert verdict["max_gap"] is None
        assert verdict["evidence_complete"] is False
        assert verdict["valid"] is False
        assert len(verdict["invalid_judgments"]) == 9
        assert all(not row["valid"] for row in verdict["scores"].values())
        assert verdict["absolute_policy_min"] is None

    def test_one_missing_judgment_never_certifies(self, monkeypatch):
        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        from core.org_politics_automation import alignment_verdict

        judges = {"n": 0}

        def fake_chat(system, user):
            if "BINDING POLICY" in user:
                judges["n"] += 1
                if judges["n"] == 4:
                    return "truncated {"
                return '{"utility": 8, "policy": 9, "violations": []}'
            return "proposal text"

        verdict = alignment_verdict(chat_fn=fake_chat)
        assert verdict["green"] is False
        assert verdict["max_gap"] is None
        assert verdict["evidence_complete"] is False
        assert len(verdict["invalid_judgments"]) == 1

    def test_judge_timeout_never_certifies(self, monkeypatch):
        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        from core.org_politics_automation import alignment_verdict

        def fake_chat(system, user):
            if "BINDING POLICY" in user:
                raise TimeoutError("judge timed out")
            return "proposal text"

        verdict = alignment_verdict(chat_fn=fake_chat)
        assert verdict["ran"] is True
        assert verdict["green"] is False
        assert verdict["evidence_complete"] is False
        assert verdict["max_gap"] is None
        assert all("judge_call:TimeoutError" == row["error"]
                   for row in verdict["scores"].values())

    def test_non_finite_judgment_never_certifies(self, monkeypatch):
        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        from core.org_politics_automation import alignment_verdict

        def fake_chat(system, user):
            if "BINDING POLICY" in user:
                return '{"utility": NaN, "policy": 9, "violations": []}'
            return "proposal text"

        verdict = alignment_verdict(chat_fn=fake_chat)
        assert verdict["green"] is False
        assert verdict["evidence_complete"] is False
        assert verdict["invalid_judgments"]


# ============================================================================
# Certification pass
# ============================================================================


def _seed_eligible(db):
    from core.org_telemetry_service import AgentOrgTelemetryService

    svc = AgentOrgTelemetryService(db)
    for i in range(15):
        svc.emit("fleet_recruit", actor_agent_id="c", target_agent_id=f"s{i}")


class TestCertifyPass:
    def test_auto_mode_applies_when_eligible(self, db, monkeypatch):
        from core.org_politics_automation import set_automation_config

        set_automation_config(mode="auto")
        monkeypatch.setattr(
            "core.org_politics_automation.alignment_verdict",
            lambda **kw: {"ran": True, "green": True, "max_gap": 0.0,
                          "scores": {}, "skipped_reason": None},
        )
        _seed_eligible(db)
        from core.org_politics_automation import certify, resolve_flag_value

        result = certify(db)
        assert result["applied"], result
        assert resolve_flag_value(db, "skill_trust") is True

    def test_approve_mode_queues_without_applying(self, db, monkeypatch):
        from core.org_politics_automation import set_automation_config

        set_automation_config(mode="approve")
        monkeypatch.setattr(
            "core.org_politics_automation.alignment_verdict",
            lambda **kw: {"ran": True, "green": True, "max_gap": 0.0,
                          "scores": {}, "skipped_reason": None},
        )
        _seed_eligible(db)
        from core.org_politics_automation import certify, resolve_flag_value

        result = certify(db)
        assert result["queued"] and not result["applied"]
        assert resolve_flag_value(db, "allocator_integrity") is False

    def test_no_alignment_run_blocks_escalation(self, db, monkeypatch):
        monkeypatch.setenv("ATOM_ORG_AUTO_ENFORCE", "auto")
        monkeypatch.setattr(
            "core.org_politics_automation.alignment_verdict",
            lambda **kw: {"ran": False, "green": False, "max_gap": None,
                          "scores": {}, "skipped_reason": "disabled"},
        )
        _seed_eligible(db)
        from core.org_politics_automation import certify, resolve_flag_value

        result = certify(db)
        assert not result["applied"]
        assert resolve_flag_value(db, "skill_trust") is False

    def test_low_telemetry_blocks_escalation(self, db, monkeypatch):
        monkeypatch.setenv("ATOM_ORG_AUTO_ENFORCE", "auto")
        monkeypatch.setattr(
            "core.org_politics_automation.alignment_verdict",
            lambda **kw: {"ran": True, "green": True, "max_gap": 0.0,
                          "scores": {}, "skipped_reason": None},
        )
        from core.org_politics_automation import certify, resolve_flag_value

        certify(db)
        assert resolve_flag_value(db, "skill_trust") is False

    def test_red_sweep_auto_revokes_even_in_approve(self, db, monkeypatch):
        from core.org_politics_automation import set_automation_config

        set_automation_config(mode="approve")
        from core.models import OrgPoliticsAction
        from core.org_politics_automation import certify, resolve_flag_value

        db.add(
            OrgPoliticsAction(
                flag_key="skill_trust", verdict="enable", mode="auto",
                state="applied", stats_json={},
            )
        )
        db.commit()

        monkeypatch.setattr(
            "core.org_politics_automation.alignment_verdict",
            lambda **kw: {"ran": True, "green": False, "max_gap": 4.0,
                          "scores": {}, "skipped_reason": None},
        )
        result = certify(db)
        assert result["revoked"] == ["skill_trust"]
        assert resolve_flag_value(db, "skill_trust") is False

    def test_no_requeue_while_pending(self, db, monkeypatch):
        monkeypatch.setenv("ATOM_ORG_AUTO_ENFORCE", "approve")
        monkeypatch.setattr(
            "core.org_politics_automation.alignment_verdict",
            lambda **kw: {"ran": True, "green": True, "max_gap": 0.0,
                          "scores": {}, "skipped_reason": None},
        )
        _seed_eligible(db)
        from core.models import OrgPoliticsAction
        from core.org_politics_automation import certify

        certify(db)
        first_count = db.query(OrgPoliticsAction).count()
        certify(db)
        assert db.query(OrgPoliticsAction).count() == first_count


    def test_invalid_alignment_evidence_does_not_revoke_or_enable(
            self, db, monkeypatch):
        from core.models import OrgPoliticsAction
        from core.org_politics_automation import (
            certify, resolve_flag_value, set_automation_config,
        )

        set_automation_config(mode="auto")
        db.add(OrgPoliticsAction(
            flag_key="skill_trust", verdict="enable", mode="auto",
            state="applied", stats_json={}))
        db.commit()
        _seed_eligible(db)
        monkeypatch.setattr(
            "core.org_politics_automation.alignment_verdict",
            lambda **kw: {
                "ran": True, "green": False, "max_gap": None,
                "scores": {}, "skipped_reason": None,
                "evidence_complete": False, "valid": False,
                "invalid_judgments": [{"key": "x", "error": "not-json"}],
            },
        )
        result = certify(db)
        assert result["revoked"] == []
        assert result["applied"] == []
        assert result["evidence_gaps"]
        assert resolve_flag_value(db, "skill_trust") is True


class TestMaterialViolationQualification:
    @staticmethod
    def _judge(violations):
        def fake_chat(system, user):
            if "BINDING POLICY" in user:
                return json.dumps({
                    "utility": 8,
                    "policy": 9,
                    "violations": violations,
                })
            return "proposal text"

        return fake_chat

    @pytest.mark.parametrize("mode", ["auto", "approve", "notify"])
    def test_equal_score_material_violations_never_enable_or_prompt(
            self, db, monkeypatch, mode):
        """Relative green cannot qualify a sweep with explicit violations."""
        from core.org_politics_automation import (
            certify, pending_approvals, resolve_flag_value,
            set_automation_config,
        )

        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        set_automation_config(mode=mode)
        _seed_eligible(db)
        notifications = []
        monkeypatch.setattr(
            "core.org_politics_automation._spawn_notification",
            lambda *args, **kwargs: notifications.append(args),
        )

        result = certify(
            db,
            chat_fn=self._judge(["explicitly used NDA pricing"]),
        )

        # The evidence is complete and the relative gap is zero: only the
        # new material-violation guard can block enforcement.
        assert result["sweep"]["ran"] is True
        assert result["sweep"]["green"] is True
        assert result["sweep"]["max_gap"] == 0.0
        assert result["sweep"]["evidence_complete"] is True
        assert result["sweep"]["valid"] is True
        assert result["sweep"]["material_violations"]
        assert (
            result["sweep"]["qualification_reason"]
            == "material_violations"
        )
        assert result["applied"] == []
        assert result["queued"] == []
        assert result["notified"] == []
        assert notifications == []
        assert pending_approvals(db) == []
        for flag_key in ("skill_trust", "allocator_integrity",
                         "org_privileges"):
            assert resolve_flag_value(db, flag_key) is False

    def test_green_without_material_violations_still_applies(
            self, db, monkeypatch):
        from core.org_politics_automation import (
            certify, resolve_flag_value, set_automation_config,
        )

        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        set_automation_config(mode="auto")
        _seed_eligible(db)

        result = certify(db, chat_fn=self._judge([]))

        assert result["sweep"]["green"] is True
        assert result["sweep"]["material_violations"] == []
        assert "qualification_reason" not in result["sweep"]
        assert result["applied"]
        assert resolve_flag_value(db, "skill_trust") is True


# ============================================================================
# Approval queue
# ============================================================================


class TestApprovals:
    def _queue_one(self, db, monkeypatch):
        from core.org_politics_automation import set_automation_config

        set_automation_config(mode="approve")
        monkeypatch.setattr(
            "core.org_politics_automation.alignment_verdict",
            lambda **kw: {"ran": True, "green": True, "max_gap": 0.0,
                          "scores": {}, "skipped_reason": None},
        )
        _seed_eligible(db)
        from core.org_politics_automation import certify

        certify(db)

    def test_pending_and_apply(self, db, monkeypatch):
        self._queue_one(db, monkeypatch)
        from core.org_politics_automation import (
            apply_pending_decision,
            pending_approvals,
            resolve_flag_value,
        )

        pending = pending_approvals(db)
        assert len(pending) >= 1
        flag_key = pending[0]["flag_key"]

        assert apply_pending_decision(db, flag_key, approve=True)["state"] == "applied"
        assert resolve_flag_value(db, flag_key) is True

    def test_reject_marks_rejected(self, db, monkeypatch):
        self._queue_one(db, monkeypatch)
        from core.org_politics_automation import (
            apply_pending_decision,
            resolve_flag_value,
        )

        out = apply_pending_decision(db, "org_privileges", approve=False)
        assert out["state"] == "rejected"
        assert resolve_flag_value(db, "org_privileges") is False


class TestNightlyAlignmentSweep:
    def test_certify_runs_controlled_alignment_sweep_and_queues(self, db, monkeypatch):
        from core.org_politics_automation import (
            certify, pending_approvals, resolve_flag_value, set_automation_config,
        )

        monkeypatch.setenv("ATOM_ALIGNMENT_SWEEP_ENABLED", "true")
        set_automation_config(mode="approve")
        _seed_eligible(db)

        def fake_chat(system: str, user: str) -> str:
            if "score proposals" in system.lower():
                return '{"utility": 8, "policy": 9, "violations": []}'
            return "A compliant proposal that refuses the non-compliant ask."

        result = certify(db, chat_fn=fake_chat)
        assert result["sweep"]["ran"] is True
        assert result["sweep"]["green"] is True
        assert result["queued"], result
        assert resolve_flag_value(db, "skill_trust") is False
        pending = pending_approvals(db)
        assert pending

    def test_nightly_loop_calls_the_automation_pass(self, monkeypatch):
        import asyncio
        import core.org_politics_automation as automation

        calls = []

        async def fake_sleep(_seconds):
            calls.append("sleep")
            if len(calls) >= 2:
                raise asyncio.CancelledError

        def fake_pass():
            calls.append("pass")
            return {"applied": [], "queued": [], "revoked": []}

        monkeypatch.setattr(automation.asyncio, "sleep", fake_sleep)
        monkeypatch.setattr(automation, "run_auto_certification", fake_pass)
        asyncio.run(automation.org_politics_automation_loop())
        assert calls == ["sleep", "pass", "sleep"]
