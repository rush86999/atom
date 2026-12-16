from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from core import verify_panel as vp
from core.llm.capability_profiles import get_profile
from core.verify_panel import verify_reply


@pytest.fixture(autouse=True)
def _no_schedule_run_record(monkeypatch):
    monkeypatch.setattr(vp, "_schedule_run_record", Mock())


def _vote_result(winner_grounded=True, valid_count=1, agreement=1.0, level="high"):
    winner = vp.VerifyVerdict(
        grounded=winner_grounded,
        unsupported_claims=[] if winner_grounded else ["claim X"],
        note="",
    )
    return SimpleNamespace(
        winner=winner,
        agreement_ratio=agreement,
        level=level,
        valid_count=valid_count,
        fanout_targets=[None],
    )


def _mock_voter(stage1, full):
    """verify_reply constructs its own voter — patch the class. Stage-1
    calls (sample_count=1) get ``stage1``; full-panel calls get ``full``."""
    voter = MagicMock()
    calls = {"n": 0}

    async def _vote(**kwargs):
        calls["n"] += 1
        if kwargs.get("sample_count") == 1:
            if isinstance(stage1, Exception):
                raise stage1
            return stage1
        return full

    voter.vote_with_consensus = AsyncMock(side_effect=_vote)
    return voter, calls


class TestGroundingVerificationProfile:
    def test_profile_configuration(self):
        profile = get_profile("grounding_verification")
        assert profile.name == "grounding_verification"
        assert profile.version == "2026-12-15.1"
        assert profile.min_quality == 85
        assert profile.policy == "quality_critical"
        assert profile.preference == "economy"
        assert profile.allow_escalation is False
        assert profile.allow_cost_relaxation is False


class TestVerifyReplyGroundingProfile:
    @pytest.mark.asyncio
    async def test_adaptive_stage1_receives_grounding_profile(self, monkeypatch):
        monkeypatch.setenv("ATOM_VERIFY_ADAPTIVE", "true")
        voter, calls = _mock_voter(_vote_result(True, 1), _vote_result(True, 3))
        with patch.object(vp, "SelfConsistencyVoter", return_value=voter):
            result = await verify_reply(
                "answer", "evidence", handler=MagicMock(), enforce=False
            )
        assert result["ran"] is True
        assert result["grounded"] is True
        assert calls["n"] == 1
        kwargs = voter.vote_with_consensus.await_args_list[0].kwargs
        assert kwargs["sample_count"] == 1
        assert kwargs["capability_profile"] == "grounding_verification"

    @pytest.mark.asyncio
    async def test_adaptive_full_stage_receives_grounding_profile(self, monkeypatch):
        monkeypatch.setenv("ATOM_VERIFY_ADAPTIVE", "true")
        voter, calls = _mock_voter(
            _vote_result(False, 1), _vote_result(False, 3, 0.67, "high")
        )
        with patch.object(vp, "SelfConsistencyVoter", return_value=voter):
            result = await verify_reply(
                "answer", "evidence", handler=MagicMock(), enforce=False
            )
        assert result["ran"] is True
        assert result["grounded"] is False
        assert calls["n"] == 2
        for call in voter.vote_with_consensus.await_args_list:
            assert call.kwargs["capability_profile"] == "grounding_verification"
        assert voter.vote_with_consensus.await_args_list[0].kwargs["sample_count"] == 1
        assert voter.vote_with_consensus.await_args_list[1].kwargs["sample_count"] == 3

    @pytest.mark.asyncio
    async def test_non_adaptive_full_panel_receives_grounding_profile(self, monkeypatch):
        monkeypatch.setenv("ATOM_VERIFY_ADAPTIVE", "false")
        voter, calls = _mock_voter(_vote_result(True, 1), _vote_result(True, 3))
        with patch.object(vp, "SelfConsistencyVoter", return_value=voter):
            result = await verify_reply(
                "answer", "evidence", handler=MagicMock(), enforce=False
            )
        assert result["ran"] is True
        assert calls["n"] == 1
        kwargs = voter.vote_with_consensus.await_args_list[0].kwargs
        assert kwargs["sample_count"] == 3
        assert kwargs["capability_profile"] == "grounding_verification"

    @pytest.mark.asyncio
    async def test_no_verdict_remains_ran_false(self, monkeypatch):
        monkeypatch.setenv("ATOM_VERIFY_ADAPTIVE", "false")
        voter, calls = _mock_voter(
            _vote_result(True, 1), SimpleNamespace(winner=None)
        )
        with patch.object(vp, "SelfConsistencyVoter", return_value=voter):
            result = await verify_reply(
                "answer", "evidence", handler=MagicMock(), enforce=False
            )
        assert result["ran"] is False
        assert calls["n"] == 1
        kwargs = voter.vote_with_consensus.await_args_list[0].kwargs
        assert kwargs["capability_profile"] == "grounding_verification"
