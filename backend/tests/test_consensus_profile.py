import asyncio

import core.hallucination_config as hallucination_config
from core.llm import self_consistency_voter as scv


class FakeHandler:
    def __init__(self):
        self.ranking_calls = []
        self.calls = []
        self._sample_index = 0

    def analyze_query_complexity(self, prompt):
        return "moderate"

    def get_ranked_providers(self, complexity, **kwargs):
        self.ranking_calls.append((complexity, dict(kwargs)))
        return [("prov-a", "model-a"), ("prov-b", "model-b")]

    async def generate_structured_response(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("task_type") == "usc_judge":
            return {"best_index": 2}
        idx = self._sample_index
        self._sample_index += 1
        return {"plan": idx}


def _enable_vote_paths(monkeypatch):
    monkeypatch.setattr(hallucination_config, "is_sc_fanout_enabled", lambda: True)
    monkeypatch.setattr(hallucination_config, "is_usc_fallback_enabled", lambda: True)
    monkeypatch.setattr(hallucination_config, "is_moa_diversity_enabled", lambda: False)
    monkeypatch.setattr(hallucination_config, "is_sc_soft_enabled", lambda: False)
    monkeypatch.setattr(
        hallucination_config, "get_sc_hash_algo", lambda: scv.HASH_ALGO_LEGACY
    )


def test_capability_profile_reaches_samples_ranking_and_judge(monkeypatch):
    _enable_vote_paths(monkeypatch)
    handler = FakeHandler()
    voter = scv.SelfConsistencyVoter(handler)

    result = asyncio.run(
        voter.vote_with_consensus(
            prompt="choose an action",
            response_model=dict,
            sample_count=3,
            capability_profile="strict-json",
        )
    )

    sample_calls = [c for c in handler.calls if c.get("task_type") != "usc_judge"]
    judge_calls = [c for c in handler.calls if c.get("task_type") == "usc_judge"]

    assert len(sample_calls) == 3
    assert all(c.get("capability_profile") == "strict-json" for c in sample_calls)

    assert len(handler.ranking_calls) == 1
    complexity, ranking_kwargs = handler.ranking_calls[0]
    assert complexity == "moderate"
    assert ranking_kwargs == {
        "requires_structured": True,
        "capability_profile": "strict-json",
    }

    assert len(judge_calls) == 1
    assert judge_calls[0].get("capability_profile") == "strict-json"
    assert result.selection == "usc-judge"
    assert result.winner == {"plan": 2}


def test_unprofiled_vote_with_consensus_omits_capability_profile_keyword(monkeypatch):
    _enable_vote_paths(monkeypatch)
    handler = FakeHandler()
    voter = scv.SelfConsistencyVoter(handler)

    result = asyncio.run(
        voter.vote_with_consensus(
            prompt="choose an action",
            response_model=dict,
            sample_count=3,
        )
    )

    sample_calls = [c for c in handler.calls if c.get("task_type") != "usc_judge"]
    judge_calls = [c for c in handler.calls if c.get("task_type") == "usc_judge"]

    assert len(sample_calls) == 3
    assert all("capability_profile" not in c for c in sample_calls)
    assert len(judge_calls) == 1
    assert "capability_profile" not in judge_calls[0]

    assert len(handler.ranking_calls) == 1
    complexity, ranking_kwargs = handler.ranking_calls[0]
    assert complexity == "moderate"
    assert ranking_kwargs == {}

    assert result.selection == "usc-judge"
    assert result.winner == {"plan": 2}


def test_legacy_vote_omits_capability_profile_keyword(monkeypatch):
    _enable_vote_paths(monkeypatch)
    handler = FakeHandler()
    voter = scv.SelfConsistencyVoter(handler)

    result = asyncio.run(
        voter.vote(
            prompt="choose an action",
            response_model=dict,
            sample_count=3,
        )
    )

    assert result == {"plan": 0}
    assert len(handler.calls) == 3
    assert all("capability_profile" not in c for c in handler.calls)
    assert len(handler.ranking_calls) == 1
    assert handler.ranking_calls[0][1] == {}
