"""Self-consistency voter for irreversible-action decisions.

Phase 2 hallucination mitigation, Workstream C. Implements the Wang et al.
self-consistency pattern: sample the same structured-action prompt N times
at varying temperatures, then pick the majority-vote plan. The winning
plan is returned to the caller, which executes it exactly once.

Hard invariants (enforced by test C1):

  * This module imports ONLY ``BYOKHandler`` (and stdlib / typing). It
    MUST NOT import ``UnifiedActionExecutor`` or any adapter. The voter
    never executes anything — execution is the caller's job.
  * All N samples route through the same BYOKHandler instance, so the
    provider-family invariant is structural (preserved by BYOKHandler,
    not re-implemented here).

Cascade routing composes naturally: each sample call passes
``cascade=True`` to the handler, which means schema-validation failures
inside an individual sample escalate to the same-provider flagship
transparently to the voter.

Reference: Wang et al., "Self-Consistency Improves Chain of Thought
Reasoning in Language Models" (2022). See
``docs/architecture/CONTEXT_MEMORY.md`` for how this fits with the
broader hallucination-mitigation stack.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any, TypeVar

from core.hallucination_config import (
    get_self_consistency_high_threshold,
    get_self_consistency_partial_threshold,
    get_self_consistency_samples,
    get_temperature_spread,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


# Tri-state level constants — mirror core.selector_confidence_service.
# Kept at module scope so callers (audit writers, ProposalService gating)
# can compare without re-importing the dataclass.
LEVEL_HIGH = "high"
LEVEL_PARTIAL = "partial"
LEVEL_AMBIGUOUS = "ambiguous"

# Hash-algorithm identifiers (R83 #8). Recorded on VoteResult + the
# SelfConsistencyVote audit row. Rows written before the JCS switch have
# NULL hash_algo and implicitly used the legacy scheme — version, don't
# migrate: hashes under different algorithms are NOT interchangeable.
HASH_ALGO_JCS = "jcs-sha256"  # RFC 8785 canonicalization + SHA-256
HASH_ALGO_LEGACY = "sha256-sortkeys"  # json.dumps(sort_keys=True) — fits String(16)


@dataclass(frozen=True)
class VoteResult:
    """Outcome of a self-consistency vote (shadow + audit shape).

    Mirrors the ``MatchConfidence`` shape from ``selector_confidence_service``
    so downstream gating logic (ProposalService dispatch, audit writing) can
    treat the two layers symmetrically.

    Attributes:
        winner: The modal plan (Pydantic model / dict / namespace), or
            ``None`` if every sample failed.
        agreement_ratio: ``winner_count / valid_count``. ``0.0`` when no
            valid samples were drawn.
        level: Tri-state — ``high`` / ``partial`` / ``ambiguous``. Derived
            from ``agreement_ratio`` via ``_level_from_agreement()``.
        sample_count: Total samples drawn (including failures).
        valid_count: Samples that returned non-None.
        winner_count: Samples sharing the modal hash (≥1).
        distinct_hashes: Unique plan hashes among valid samples.
        temperatures: The per-sample temperature spread used.
        winner_hash: SHA-256 (truncated to 16 hex chars for log readability)
            of the modal plan, or ``None`` if no winner.
        hash_algo: Algorithm that produced ``winner_hash`` — ``"jcs-sha256"``
            (RFC 8785 canonicalization, current) or ``"sha256-sortkeys"``
            (legacy pre-JCS rows persist with NULL ``hash_algo`` and must be
            compared only against other legacy rows). Hashes from different
            algorithms are NOT interchangeable — compare the pair
            (hash_algo, winner_hash), never the hash alone.
        prompt_hash: SHA-256 (16 hex chars) of the input prompt — for
            audit-row correlation across the vote + execute lifecycle.
    """

    winner: Any
    agreement_ratio: float
    level: str
    sample_count: int
    valid_count: int
    winner_count: int
    distinct_hashes: int
    temperatures: list[float] = field(default_factory=list)
    winner_hash: str | None = None
    hash_algo: str | None = None
    prompt_hash: str | None = None
    # R83 #1 observability (runtime-only, not persisted): per-sample pin as
    # "provider/model", or None when the sample ran through normal routing.
    fanout_targets: list[str] | None = None
    selection: str = "majority"  # majority | usc-judge | lowest-temp

    @property
    def is_high(self) -> bool:
        return self.level == LEVEL_HIGH

    @property
    def requires_review(self) -> bool:
        """True when the vote should route to ProposalService.

        Only true for partial/ambiguous outcomes. ``high`` auto-executes.
        """
        return self.level in {LEVEL_PARTIAL, LEVEL_AMBIGUOUS}

    @property
    def is_no_samples(self) -> bool:
        """True when every sample failed (no valid plan returned)."""
        return self.winner is None and self.valid_count == 0


# Heuristic list of action verbs/prefixes that mark a plan as irreversible.
# A plan is irreversible if any of its action-bearing fields matches one of
# these patterns (case-insensitive). Read-only verbs (search, browse, get,
# list, query) are intentionally absent.
_IRREVERSIBLE_PATTERNS: tuple[str, ...] = (
    "send_",
    "create_",
    "update_",
    "delete_",
    "remove_",
    "bulk_",
    "transfer",
    "payment",
    "charge",
    "refund",
    "purchase",
    "deploy",
    "execute_",
    "publish",
    "submit_",
)


class SelfConsistencyVoter:
    """N-sample majority vote on a structured action plan.

    The voter never executes anything. It only invokes
    ``BYOKHandler.generate_structured_response`` N times at varying
    temperatures and returns the modal result. The caller executes the
    winning plan exactly once.

    Usage (from ``LLMService.generate_structured``):

        voter = SelfConsistencyVoter(handler=handler, db=db, tenant_id=tid)
        winning_plan = await voter.vote(
            prompt=prompt,
            response_model=ActionPlan,
            temperature=0.7,
            max_tokens=1000,
            agent_id=agent_id,
            cascade=cascade_on,
        )
        # Caller executes winning_plan exactly once.
    """

    def __init__(self, handler: Any, db: Any = None, tenant_id: str | None = None) -> None:
        self.handler = handler
        self.db = db
        self.tenant_id = tenant_id

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def vote(
        self,
        prompt: str,
        response_model: type[T],
        temperature: float = 0.7,
        max_tokens: int = 1000,
        agent_id: str | None = None,
        cascade: bool = False,
        sample_count: int | None = None,
        **kwargs: Any,
    ) -> T | None:
        """Draw N samples and return the majority-vote winner.

        Args:
            prompt: The decision/action-planning prompt.
            response_model: Pydantic (or equivalent) class the handler
                resolves the response into. Same model is used for all
                N samples.
            temperature: Base temperature. The actual per-sample
                temperatures come from ``get_temperature_spread(n)``
                centered around this value (default 0.7).
            max_tokens: Per-sample token cap.
            agent_id: Optional agent context, forwarded to the handler.
            cascade: When True, each sample call passes ``cascade=True``
                to the handler so individual samples can escalate on
                schema-validation failures.
            sample_count: Override the env-driven default
                (``ATOM_SELF_CONSISTENCY_SAMPLES``). Caller does not
                normally set this; the voter resolves it from config.

        Returns:
            The modal sample, or ``None`` if every sample failed.
        """
        n = sample_count if sample_count is not None else get_self_consistency_samples()
        n = max(1, n)
        temps = self._temperatures_for(n, base=temperature)

        # Extract known kwargs ONCE outside the per-sample closure so every
        # sample sees the same values (kwargs.pop inside the loop would
        # mutate the captured dict across iterations — only the first sample
        # would receive the caller's system_instruction/task_type/etc. and
        # samples 2..N would silently fall back to defaults).
        system_instruction = kwargs.pop("system_instruction", "You are a helpful assistant.")
        task_type = kwargs.pop("task_type", None)
        chain_id = kwargs.pop("chain_id", None)
        image_payload = kwargs.pop("image_payload", None)

        # P4a (W3): diversity-aware init — rotate a perspective overlay per
        # sample so each sample approaches the problem differently
        # (arXiv 2601.19921). Disabled by default (kill-switch parity).
        from core.hallucination_config import is_moa_diversity_enabled
        overlays = self.diversity_overlays(n, enabled=is_moa_diversity_enabled())

        # R83 #1: same fan-out pins as vote_with_consensus.
        fanout = self._resolve_fanout_targets(n, prompt=prompt)

        async def _one(temp: float, idx: int) -> T | None:
            overlay = overlays[idx] if idx < len(overlays) else ""
            sample_sys = f"{system_instruction}\n\n{overlay}" if overlay else system_instruction
            try:
                return await self.handler.generate_structured_response(
                    prompt=prompt,
                    system_instruction=sample_sys,
                    response_model=response_model,
                    temperature=temp,
                    max_tokens=max_tokens,
                    task_type=task_type,
                    agent_id=agent_id,
                    chain_id=chain_id,
                    image_payload=image_payload,
                    cascade=cascade,
                    # R72 F: voter samples must never re-trigger MoA.
                    allow_moa=False,
                    provider_model=fanout[idx],
                    **kwargs,
                )
            except Exception as exc:
                # One sample failing must not crash the whole vote. The
                # majority is decided over the survivors; if every sample
                # fails, we return None and the caller falls back to its
                # normal "no plan" path.
                logger.warning(f"Self-consistency sample failed at temp={temp}: {exc}")
                return None

        samples = await asyncio.gather(*[_one(t, i) for i, t in enumerate(temps)])
        valid = [s for s in samples if s is not None]
        if not valid:
            return None
        if len(valid) == 1:
            return valid[0]
        return self._majority_vote(valid)

    async def vote_with_consensus(
        self,
        prompt: str,
        response_model: type[T],
        temperature: float = 0.7,
        max_tokens: int = 1000,
        agent_id: str | None = None,
        cascade: bool = False,
        sample_count: int | None = None,
        allow_usc_judge: bool = True,
        capability_profile: str | None = None,
        **kwargs: Any,
    ) -> VoteResult:
        """Draw N samples and return the modal plan + agreement metadata.

        Shadow + audit variant. Use this (instead of ``vote``) when you need
        to write a ``SelfConsistencyVote`` audit row or gate execution on
        the agreement level. The bare ``vote()`` method is preserved for
        backward compatibility with simpler callers.

        Same hard invariants as ``vote()``: never executes anything, never
        imports the executor. Caller runs the winner exactly once.

        Args: same as ``vote()``. ``allow_usc_judge=False`` skips the USC
        judge call on all-distinct votes and falls straight back to the
        lowest-temperature sample — the verify panel passes False in shadow
        mode, where the judge's pick is recorded but cannot change anything
        (live 2026-09-09: the judge picked index 0, the exact sample the
        free fallback would have chosen).

        Returns:
            A ``VoteResult``. ``winner`` is ``None`` if every sample failed.
        """
        n = sample_count if sample_count is not None else get_self_consistency_samples()
        n = max(1, n)
        temps = self._temperatures_for(n, base=temperature)
        prompt_hash = self._hash_prompt(prompt)

        # Extract known kwargs ONCE outside the per-sample closure so the
        # second/third samples see the same values (kwargs.pop inside the
        # loop would mutate the captured dict across iterations).
        system_instruction = kwargs.pop("system_instruction", "You are a helpful assistant.")
        task_type = kwargs.pop("task_type", None)
        chain_id = kwargs.pop("chain_id", None)
        image_payload = kwargs.pop("image_payload", None)

        # P4a (W3): diversity-aware init — same per-sample overlay mechanism
        # as ``vote()`` (arXiv 2601.19921). Disabled by default.
        from core.hallucination_config import is_moa_diversity_enabled
        overlays = self.diversity_overlays(n, enabled=is_moa_diversity_enabled())

        # R83 #1: per-sample (provider, model) pins across available handlers
        # (all-None when fan-out is off / unavailable — silent degradation).
        if capability_profile is None:
            fanout = self._resolve_fanout_targets(n, prompt=prompt)
        else:
            fanout = self._resolve_fanout_targets(
                n, prompt=prompt, capability_profile=capability_profile
            )
        fanout_labels = [f"{t[0]}/{t[1]}" if t else None for t in fanout]

        profile_kwargs = (
            {"capability_profile": capability_profile}
            if capability_profile is not None
            else {}
        )

        async def _one(temp: float, idx: int) -> T | None:
            overlay = overlays[idx] if idx < len(overlays) else ""
            sample_sys = f"{system_instruction}\n\n{overlay}" if overlay else system_instruction
            try:
                return await self.handler.generate_structured_response(
                    prompt=prompt,
                    system_instruction=sample_sys,
                    response_model=response_model,
                    temperature=temp,
                    max_tokens=max_tokens,
                    task_type=task_type,
                    agent_id=agent_id,
                    chain_id=chain_id,
                    image_payload=image_payload,
                    cascade=cascade,
                    # R72 F: voter samples must never re-trigger MoA.
                    allow_moa=False,
                    provider_model=fanout[idx],
                    **profile_kwargs,
                )
            except Exception as exc:
                logger.warning(f"Self-consistency sample failed at temp={temp}: {exc}")
                return None

        samples = await asyncio.gather(*[_one(t, i) for i, t in enumerate(temps)])
        valid = [s for s in samples if s is not None]

        if not valid:
            return VoteResult(
                winner=None,
                agreement_ratio=0.0,
                level=LEVEL_AMBIGUOUS,
                sample_count=n,
                valid_count=0,
                winner_count=0,
                distinct_hashes=0,
                temperatures=temps,
                winner_hash=None,
                hash_algo=None,
                prompt_hash=prompt_hash,
                fanout_targets=fanout_labels,
            )

        if len(valid) == 1:
            single_hash = self._hash_sample(valid[0])
            return VoteResult(
                winner=valid[0],
                agreement_ratio=1.0,
                level=self._level_from_agreement(1.0),
                sample_count=n,
                valid_count=1,
                winner_count=1,
                distinct_hashes=1,
                temperatures=temps,
                winner_hash=single_hash[:16],
                hash_algo=self._effective_hash_algo(),
                prompt_hash=prompt_hash,
                fanout_targets=fanout_labels,
            )

        # Majority vote over hash-normalized samples.
        counts: dict[str, list[int]] = {}
        for idx, s in enumerate(valid):
            h = self._hash_sample(s)
            counts.setdefault(h, []).append(idx)

        winner_hash: str | None = None
        winner_count = 0
        for h, idxs in counts.items():
            if len(idxs) > winner_count:
                winner_hash = h
                winner_count = len(idxs)

        # R83 #6: soft self-consistency (ACL 2024) — SHADOW only. Compute a
        # probability-weighted majority alongside the hard majority; on
        # disagreement the vote follows the HARD winner and logs
        # ``llm_soft_sc.shadow`` (soft wins only after an eval gate promotes
        # it, per the R83 plan). Samples without probability data weigh 1.0,
        # so with no stamped logprobs this whole block is a no-op.
        try:
            from core.hallucination_config import is_sc_soft_enabled
            if is_sc_soft_enabled() and winner_hash is not None:
                weights = [self._sample_weight(s) for s in valid]
                if any(w != 1.0 for w in weights):
                    weighted = {
                        h: sum(weights[i] for i in idxs)
                        for h, idxs in counts.items()
                    }
                    soft_hash = max(weighted, key=weighted.get)
                    soft_agreement = weighted[soft_hash] / sum(weighted.values())
                    if soft_hash != winner_hash:
                        logger.warning(
                            f"llm_soft_sc.shadow: soft winner {soft_hash[:8]} "
                            f"(weighted agreement {soft_agreement:.2f}) != hard "
                            f"winner {winner_hash[:8]} ({winner_count}/{len(valid)}); "
                            "following hard winner (shadow mode)"
                        )
                    else:
                        logger.info(
                            f"llm_soft_sc.shadow: soft and hard winners agree "
                            f"({winner_hash[:8]}, weighted agreement {soft_agreement:.2f})"
                        )
        except Exception as exc:
            logger.debug(f"soft self-consistency shadow skipped: {exc}")

        agreement = winner_count / len(valid)
        level = self._level_from_agreement(agreement)
        winner_idx = counts[winner_hash][0] if winner_hash is not None else 0

        if winner_count == 1:
            # All samples distinct. Universal Self-Consistency (Chen et al.,
            # ICML 2024): one budget-tier judge call picks the plan most
            # consistent with the others — recovering signal from
            # otherwise-wasted votes. Opt-in (ATOM_SC_USC_FALLBACK); any
            # failure degrades to the conservative lowest-temp sample.
            judge_idx: int | None = None
            if allow_usc_judge:
                if capability_profile is None:
                    judge_idx = await self._usc_judge_pick(valid, prompt)
                else:
                    judge_idx = await self._usc_judge_pick(
                        valid, prompt, capability_profile=capability_profile
                    )
            if judge_idx is not None:
                logger.info(
                    f"Self-consistency vote: all {len(valid)} distinct; "
                    f"USC judge picked index {judge_idx}"
                )
                return VoteResult(
                    winner=valid[judge_idx],
                    agreement_ratio=agreement,
                    level=level,
                    sample_count=n,
                    valid_count=len(valid),
                    winner_count=1,
                    distinct_hashes=len(counts),
                    temperatures=temps,
                    winner_hash=(winner_hash or "")[:16] or None,
                    prompt_hash=prompt_hash,
                    hash_algo=self._effective_hash_algo(),
                    selection="usc-judge",
                    fanout_targets=fanout_labels,
                )
            logger.warning(
                f"Self-consistency vote: all {len(valid)} samples distinct; "
                f"falling back to lowest-temperature sample"
            )
            return VoteResult(
                winner=valid[0],
                agreement_ratio=agreement,
                level=level,
                sample_count=n,
                valid_count=len(valid),
                winner_count=1,
                distinct_hashes=len(counts),
                temperatures=temps,
                winner_hash=(winner_hash or "")[:16] or None,
                prompt_hash=prompt_hash,
                hash_algo=self._effective_hash_algo(),
                selection="lowest-temp",
                fanout_targets=fanout_labels,
            )

        logger.info(
            f"Self-consistency vote: {winner_count}/{len(valid)} samples agreed "
            f"(level={level}, agreement={agreement:.2f}, hash={(winner_hash or 'none')[:8]})"
        )

        return VoteResult(
            winner=valid[winner_idx],
            agreement_ratio=agreement,
            level=level,
            sample_count=n,
            valid_count=len(valid),
            winner_count=winner_count,
            distinct_hashes=len(counts),
            temperatures=temps,
            winner_hash=(winner_hash or "")[:16] or None,
            hash_algo=self._effective_hash_algo() if winner_hash else None,
            prompt_hash=prompt_hash,
            fanout_targets=fanout_labels,
        )

    # ------------------------------------------------------------------
    # Irreversibility heuristic — exposed for callers that want to gate
    # self-consistency behind "is this action even irreversible?"
    # ------------------------------------------------------------------

    @staticmethod
    def is_irreversible(action_plan: Any) -> bool:
        """Return True if ``action_plan`` looks irreversible.

        Heuristic: walk the plan's fields looking for action-type /
        operation fields whose value matches a known destructive verb
        prefix. Anything that doesn't match returns False (the safe
        default is *not* to spend 3× LLM calls).

        Accepts dicts, pydantic models, or SimpleNamespace-like objects.
        """
        # Normalize to a dict of stringified field values.
        if action_plan is None:
            return False
        if isinstance(action_plan, dict):
            fields = action_plan
        elif hasattr(action_plan, "model_dump"):  # pydantic v2
            fields = action_plan.model_dump()
        elif hasattr(action_plan, "dict"):  # pydantic v1
            fields = action_plan.dict()
        elif hasattr(action_plan, "__dict__"):
            fields = action_plan.__dict__
        else:
            fields = {"value": str(action_plan)}

        # Bug #13: don't match substring-wise — "create_" inside
        # created_at/updated_at fields triggered 3× LLM cost on read-only
        # plans that merely carry timestamps. Match by PREFIX only, and skip
        # benign metadata fields (_at/_by/_time/_date/_count/_id...) entirely.
        # The module contract (docstring + original C5 spec) matches the
        # destructive verb in the VALUE as well as the field NAME — e.g.
        # {"action": "send_email"} — so both haystacks are checked with
        # startswith (never `in`, so mid-string occurrences stay inert).
        _BENIGN_FIELD_SUFFIXES = ("_at", "_by", "_time", "_date", "_timestamp", "_count", "_id")
        for key, val in fields.items():
            key_l = str(key).lower()
            # Skip fields that are clearly metadata (timestamps, counters, ids).
            if any(key_l.endswith(suffix) for suffix in _BENIGN_FIELD_SUFFIXES):
                continue
            val_l = str(val).lower() if isinstance(val, str) else ""
            for pat in _IRREVERSIBLE_PATTERNS:
                if key_l.startswith(pat) or val_l.startswith(pat):
                    return True
        return False

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def _sample_weight(sample: Any) -> float:
        """Soft-SC weight (R83 #6): exp(mean token logprob), or 1.0.

        exp(mean logprob) = geometric-mean token probability — a stable
        per-sample confidence in [0, 1]. Unstamped samples (no logprobs
        available, non-writable model) weigh exactly 1.0, i.e. hard-vote
        semantics.
        """
        import math

        lp = getattr(sample, "_atom_mean_logprob", None)
        if isinstance(lp, (int, float)):
            try:
                return math.exp(max(lp, -700.0))  # guard exp underflow
            except (OverflowError, ValueError):
                return 1.0
        return 1.0

    def _resolve_fanout_targets(
        self,
        n: int,
        prompt: str = "",
        capability_profile: str | None = None,
    ) -> list[tuple | None]:
        """R83 #1: per-sample (provider, model) pins across AVAILABLE handlers.

        Candidates come from the handler's own ranking
        (``get_ranked_providers``) — NEVER a fixed provider list. Any
        resolution failure, a single candidate, or an unrankable handler
        returns all-``None`` pins: every sample runs through the handler's
        normal routing (silent single-handler degradation, one INFO log).

        ``get_ranked_providers`` REQUIRES the query complexity (it is the first
        positional parameter). This used to call ``ranked()`` with no
        arguments, so every fan-out raised ``TypeError: missing 1 required
        positional argument: 'complexity'`` and silently degraded to unpinned
        samples — visible live as "SC fan-out: ranking failed … samples
        unpinned" on every judged turn. The complexity is derived from the
        prompt with the handler's own analyzer so the pins match the routing the
        samples would otherwise get; a handler without an analyzer falls back to
        MODERATE rather than to no ranking at all.
        """
        from core.hallucination_config import is_sc_fanout_enabled

        if not is_sc_fanout_enabled():
            return [None] * n

        ranked = getattr(self.handler, "get_ranked_providers", None)
        if ranked is None:
            logger.info(
                "SC fan-out: handler has no get_ranked_providers; "
                "running all samples unpinned"
            )
            return [None] * n

        complexity = None
        analyzer = getattr(self.handler, "analyze_query_complexity", None)
        if callable(analyzer) and prompt:
            try:
                complexity = analyzer(prompt)
            except Exception as exc:  # noqa: BLE001 — fall back to MODERATE
                logger.debug(f"SC fan-out: complexity probe failed ({exc})")
        if complexity is None:
            try:
                from core.llm.byok_handler import QueryComplexity

                complexity = QueryComplexity.MODERATE
            except Exception as exc:  # noqa: BLE001 — ranking needs no probe
                logger.info(f"SC fan-out: ranking unavailable ({exc}); samples unpinned")
                return [None] * n

        try:
            if capability_profile is None:
                candidates = list(ranked(complexity))
            else:
                candidates = list(
                    ranked(
                        complexity,
                        requires_structured=True,
                        capability_profile=capability_profile,
                    )
                )
        except Exception as exc:
            logger.info(f"SC fan-out: ranking failed ({exc}); samples unpinned")
            return [None] * n

        candidates = [
            c for c in candidates
            if isinstance(c, tuple) and len(c) == 2 and all(c)
        ]
        if len(candidates) < 2:
            logger.info(
                f"SC fan-out: {len(candidates)} candidate(s) available; "
                "running all samples unpinned"
            )
            return [None] * n

        targets = [candidates[i % len(candidates)] for i in range(n)]
        logger.info(
            f"SC fan-out: spreading {n} samples across {len(candidates)} "
            f"handlers: {[f'{p}/{m}' for p, m in targets]}"
        )
        return targets

    @staticmethod
    def _temperatures_for(n: int, base: float = 0.7) -> list[float]:
        """Spread of N temperatures centered on ``base``.

        Uses ``hallucination_config.get_temperature_spread(n)`` which
        produces values like ``[0.6, 0.7, 0.8]`` for n=3, centered on 0.7.
        The ``base`` argument offsets the spread if the caller specified a
        non-default base temperature.
        """
        spread = get_temperature_spread(n)
        if base == 0.7:
            return spread
        # Re-center on the caller's base temperature.
        offset = base - 0.7
        return [max(0.0, min(1.5, round(t + offset, 2))) for t in spread]

    # ------------------------------------------------------------------
    # P4a (W3): diversity-aware initialization.
    # arXiv 2601.19921 ("Demystifying MAD"): diversity-aware init improves the
    # prior probability of MAD success WITHOUT changing update dynamics. The
    # win comes from starting samples with varied perspectives, not from more
    # rounds. This rotates a per-sample system_instruction overlay so each
    # sample approaches the problem from a different angle.
    # ------------------------------------------------------------------
    _DIVERSITY_PERSPECTIVES: list[str] = [
        "Approach this methodically, step by step.",
        "Consider edge cases and what could go wrong first.",
        "Be concise and direct; favor the simplest correct answer.",
        "Reason from first principles before committing to an approach.",
    ]

    @classmethod
    def diversity_overlays(cls, n: int, enabled: bool = False) -> list[str]:
        """Return N system_instruction overlays (diversity-aware init).

        When ``enabled`` is False (the default / current behavior), returns a
        list of empty strings so callers see no overlay (kill-switch parity).
        When True, cycles through perspective prompts so samples diverge.
        """
        if not enabled or n <= 0:
            return ["" for _ in range(max(1, n))]
        return [cls._DIVERSITY_PERSPECTIVES[i % len(cls._DIVERSITY_PERSPECTIVES)] for i in range(n)]

    @staticmethod
    def _sample_payload(sample: Any) -> Any:
        """Normalize a sample to a JSON-compatible payload for hashing."""
        if hasattr(sample, "model_dump"):  # pydantic v2
            return sample.model_dump(mode="json")
        if hasattr(sample, "dict"):  # pydantic v1
            return sample.dict()
        if isinstance(sample, dict):
            return sample
        return {"value": str(sample)}

    @staticmethod
    def _hash_sample_legacy(sample: Any) -> str:
        """Legacy hash: ``json.dumps(..., sort_keys=True)`` + SHA-256.

        Kept ONLY for comparing against historical audit rows (their
        ``winner_hash`` values were produced this way). Do not use for new
        votes — see ``_hash_sample``.
        """
        payload = SelfConsistencyVoter._sample_payload(sample)
        serialized = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _hash_sample(sample: Any) -> str:
        """Stable hash of a sample for majority-vote equality.

        Default (``ATOM_SC_HASH_ALGO`` unset / ``jcs-sha256``): RFC 8785
        canonicalization via the vendored ``core.llm.jcs`` — structurally
        equivalent plans hash identically regardless of field order AND
        numeric literal form (1 ≡ 1.0 ≡ 1.00).

        Kill switch ``ATOM_SC_HASH_ALGO=sha256-sortkeys`` restores the exact
        pre-R83 hashes. Any canonicalization failure (NaN/Inf, exotic
        payloads) falls back to the legacy serialization — hashing must
        never raise inside a vote.
        """
        from core.hallucination_config import get_sc_hash_algo

        payload = SelfConsistencyVoter._sample_payload(sample)
        if get_sc_hash_algo() == HASH_ALGO_JCS:
            try:
                from core.llm.jcs import jcs_sha256_hex

                return jcs_sha256_hex(payload)
            except Exception as exc:  # NaN/Inf, exotic scalars → degrade
                logger.debug(f"JCS canonicalization failed ({exc}); using legacy hash")
        serialized = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _effective_hash_algo() -> str:
        """The algorithm ``_hash_sample`` will use right now (for tagging)."""
        from core.hallucination_config import get_sc_hash_algo

        return get_sc_hash_algo()

    # ------------------------------------------------------------------
    # R83 #2: Universal Self-Consistency judge (Chen et al., ICML 2024,
    # https://arxiv.org/abs/2311.17311). Fires only on all-distinct votes.
    # One budget-tier structured call; any failure → None → caller keeps
    # the conservative lowest-temp fallback. Never raises.
    # ------------------------------------------------------------------

    _USC_JUDGE_TIMEOUT_SECONDS = 5.0

    async def _usc_judge_pick(
        self,
        valid: list[Any],
        prompt: str,
        capability_profile: str | None = None,
    ) -> int | None:
        """Return the index of the most self-consistent plan, or ``None``.

        The judge sees every distinct plan rendered as an indexed JSON list
        plus the original task prompt, and returns ``{"best_index": int}``.
        Out-of-range / malformed answers are treated as "no signal".
        """
        try:
            from core.hallucination_config import is_usc_fallback_enabled

            if not is_usc_fallback_enabled() or not valid:
                return None

            from pydantic import BaseModel

            class _USCPick(BaseModel):
                best_index: int

            plans_json = json.dumps(
                [
                    SelfConsistencyVoter._sample_payload(s)
                    for s in valid
                ],
                default=str,
            )
            judge_prompt = (
                "Task that produced these candidate plans:\n"
                f"{prompt[:2000]}\n\n"
                "Candidate plans:\n"
                f"{plans_json}\n\n"
                "All candidates differ. Pick the plan that is most likely "
                "correct and most consistent with the task requirements. "
                'Respond with {"best_index": <integer between 0 and '
                + str(len(valid) - 1)
                + ">}."
            )
            judge_kwargs = (
                {"capability_profile": capability_profile}
                if capability_profile is not None
                else {}
            )
            pick = await asyncio.wait_for(
                self.handler.generate_structured_response(
                    prompt=judge_prompt,
                    system_instruction="You are a strict, terse judge.",
                    response_model=_USCPick,
                    temperature=0.0,
                    max_tokens=64,
                    task_type="usc_judge",
                    allow_moa=False,
                    **judge_kwargs,
                ),
                timeout=self._USC_JUDGE_TIMEOUT_SECONDS,
            )
            idx = getattr(pick, "best_index", None)
            if isinstance(pick, dict):
                idx = pick.get("best_index", idx)
            if not isinstance(idx, int) or not (0 <= idx < len(valid)):
                logger.warning(f"USC judge returned invalid index {idx!r}")
                return None
            return idx
        except Exception as exc:
            logger.warning(f"USC judge fallback unavailable ({exc}); using lowest-temp")
            return None

    @staticmethod
    def hashes_match(
        row_algo: str | None,
        row_hash: str | None,
        vote_algo: str | None,
        vote_hash: str | None,
    ) -> bool:
        """Compare a stored (algo, hash) pair against a vote's pair.

        NULL ``row_algo`` means a legacy row (``sha256-sortkeys``). Hashes
        computed under different algorithms never match — legacy rows can
        only dedup against legacy hashes, never against new JCS hashes.
        """
        if not row_hash or not vote_hash:
            return False
        resolved_row_algo = row_algo or HASH_ALGO_LEGACY
        return resolved_row_algo == vote_algo and row_hash == vote_hash

    @staticmethod
    def _level_from_agreement(agreement: float) -> str:
        """Map an agreement ratio to the tri-state level.

        Mirrors ``selector_confidence_service.level_from_score``:

            agreement ≥ HIGH_THRESHOLD     → high
            PARTIAL_THRESHOLD ≤ x < HIGH   → partial
            x < PARTIAL_THRESHOLD          → ambiguous
        """
        high_t = get_self_consistency_high_threshold()
        partial_t = get_self_consistency_partial_threshold()
        if agreement >= high_t:
            return LEVEL_HIGH
        if agreement >= partial_t:
            return LEVEL_PARTIAL
        return LEVEL_AMBIGUOUS

    @staticmethod
    def _hash_prompt(prompt: str) -> str:
        """Short hash of the input prompt for audit correlation."""
        return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]

    def _majority_vote(self, samples: list[Any]) -> Any:
        """Pick the most common sample; ties go to the first seen.

        If all N samples are distinct (no majority), we log a warning and
        return the first sample (lowest temperature). This is the
        conservative path documented in Wang et al. — better to act on a
        coherent plan from a low-temperature sample than to silently pick
        at random.
        """
        counts: dict[str, list[int]] = {}
        for idx, s in enumerate(samples):
            h = self._hash_sample(s)
            counts.setdefault(h, []).append(idx)

        # Find the hash with the most occurrences. Ties → first-seen wins
        # because we iterate samples in temperature-ascending order.
        winner_hash: str | None = None
        winner_count = 0
        for h, idxs in counts.items():
            if len(idxs) > winner_count:
                winner_hash = h
                winner_count = len(idxs)

        if winner_hash is None:
            return samples[0]

        if winner_count == 1:
            # All samples distinct. Log and return the first (lowest temp).
            logger.warning(
                f"Self-consistency vote: all {len(samples)} samples distinct; "
                f"falling back to lowest-temperature sample"
            )
            return samples[0]

        # Return the first sample with the winning hash (preserves order).
        winner_idx = counts[winner_hash][0]
        logger.info(
            f"Self-consistency vote: {winner_count}/{len(samples)} samples agreed "
            f"(hash={winner_hash[:8]})"
        )
        return samples[winner_idx]
