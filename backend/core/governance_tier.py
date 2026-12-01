"""Canonical governance-tier vocabulary and run-time narrowing.

``AgentRegistry.status`` carries two different concepts in this codebase:

* a *governance maturity tier* — ``student`` / ``intern`` / ``supervised`` /
  ``autonomous``;
* a *runtime execution state* — most visibly ``running`` while an admitted
  run is in flight (and legacy/idle-style labels written by older surfaces).

Only the first group may become ``tier_at_issuance``. The sandbox issuer
correctly treats an unknown value as ``student``, but a live ``running`` row
must not erase the maturity the admission actually accepted. This module is
the single canonical conversion used by admission, dispatch and the agent
runners; it deliberately does **not** map execution states to a higher tier.

Narrowing rule: an issued tier is an upper bound, not a promotion. If the
agent's current row is a lower canonical tier (a real demotion), the lower
tier wins. If the row is revoked/disabled or an unrecognisable non-running
state, the result fails closed to ``student`` and the caller gets a truthful
source code.
"""
from __future__ import annotations

from typing import Optional, Tuple
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable, Any


@dataclass
class _AdmittedActionBoundary:
    agent_id: str
    workspace_id: Optional[str]
    tenant_id: Optional[str]
    verify: Callable[[Any], Optional[str]]
    active: bool = True
    coordination_phase: Optional[str] = None


_ACTION_BOUNDARY: ContextVar[Optional[_AdmittedActionBoundary]] = ContextVar(
    'admitted_action_governance', default=None)


@contextmanager
def admitted_action_boundary(*, agent_id, workspace_id, tenant_id, verify, coordination_phase=None):
    """Bind server-owned admission proof for this runner, never request data.

    The durable verifier is called for EACH action/capability read. Token reset
    isolates concurrent runs; active=False also invalidates copied contexts after
    this runner exits. This follows Python's ContextVar set/try/finally/reset
    pattern (https://docs.python.org/3/library/contextvars.html).
    """
    if coordination_phase not in (None, "descriptor", "topology"):
        raise ValueError("Unknown server-owned coordination phase")
    boundary = _AdmittedActionBoundary(str(agent_id), workspace_id, tenant_id, verify,
        coordination_phase=coordination_phase)
    token = _ACTION_BOUNDARY.set(boundary)
    try:
        yield
    finally:
        boundary.active = False
        _ACTION_BOUNDARY.reset(token)


def admitted_action_tier(db, *, agent_id, workspace_id, tenant_id):
    """Return (bound, verified tier); bound/None is a current-authority refusal.

    Other agents keep their ordinary governance lookup. A matching agent may
    never borrow this run's tier under another scope or after proof expires.
    No serialized tier, job id, or caller-supplied context can create a boundary.
    A None session asks the server-owned verifier to use its captured store;
    reasoning checks need no caller session or alternate database connection.
    """
    boundary = _ACTION_BOUNDARY.get()
    if boundary is None or boundary.agent_id != str(agent_id):
        return False, None
    if (not boundary.active or boundary.workspace_id != workspace_id
            or boundary.tenant_id != tenant_id):
        return True, None
    try:
        return True, canonical_governance_tier(boundary.verify(db))
    except Exception:
        # Unavailable proof cannot become a legacy/current-row promotion.
        return True, None

def admitted_coordination_declaration(*, agent_id):
    """Read the original phase label only; this never verifies or grants access."""
    boundary = _ACTION_BOUNDARY.get()
    if boundary is None or boundary.agent_id != str(agent_id):
        return None
    return boundary.coordination_phase


def admitted_coordination_phase(db, *, agent_id, workspace_id, tenant_id):
    """Return (bound, original phase, freshly verified tier), never a grant.

    A copied/expired context retains its declaration but no valid tier. Callers
    must refuse that phase rather than falling back to another model path;
    maturity, task policy and budget remain independent existing checks.
    """
    boundary = _ACTION_BOUNDARY.get()
    if boundary is None or boundary.agent_id != str(agent_id):
        return False, None, None
    bound, tier = admitted_action_tier(db, agent_id=agent_id,
        workspace_id=workspace_id, tenant_id=tenant_id)
    return bound, boundary.coordination_phase, tier


CANONICAL_GOVERNANCE_TIERS: Tuple[str, ...] = (
    "student",
    "intern",
    "supervised",
    "autonomous",
)

_GOVERNANCE_TIER_RANK = {
    tier: rank for rank, tier in enumerate(CANONICAL_GOVERNANCE_TIERS)
}

# Execution/transport states that are not maturity. ``running`` is handled
# explicitly because admission legitimately holds the row there while an
# admitted job executes; all other non-tier values fail closed when no issued
# tier can prove the maturity.
_EXECUTION_STATES = frozenset({
    "running",
    "idle",
    "success",
    "completed",
    "failed",
    "error",
    "pending",
    "queued",
    "waiting",
    "active",
    "inactive",
    "paused",
    "stopped",
    "deprecated",
    "deleted",
})


def canonical_governance_tier(value: object) -> Optional[str]:
    """Return a canonical maturity tier, or ``None`` for any other value.

    Whitespace/case are normalised (the stored vocabulary has historically
    appeared in both cases); nothing else is coerced.
    """
    text = str(value or "").strip().lower()
    return text if text in _GOVERNANCE_TIER_RANK else None


def governance_tier_rank(value: object) -> Optional[int]:
    """Return the ordering rank of a canonical tier, or ``None``."""
    tier = canonical_governance_tier(value)
    return _GOVERNANCE_TIER_RANK[tier] if tier is not None else None


def is_execution_state(value: object) -> bool:
    """True for a known non-maturity runtime state label."""
    return str(value or "").strip().lower() in _EXECUTION_STATES


def effective_governance_tier(
    issued_tier: object,
    current_status: object,
    *,
    current_enabled: bool = True,
) -> Tuple[str, str]:
    """Resolve the tier a run may actually use, never widening past issuance.

    Returns ``(tier, source)`` where ``source`` is one of:

    ``admission``
        The issued canonical tier is still the effective (or the current row
        is the transient ``running`` execution state for this same run).
    ``demoted``
        The current row holds a lower canonical tier; the lower tier wins.
    ``current``
        No issued tier was available; the current canonical row supplied it.
    ``revoked``
        The current row is disabled; fail closed to ``student``.
    ``unverified`` / ``current_unverified``
        No canonical maturity could be proven; fail closed to ``student``.
    """
    issued = canonical_governance_tier(issued_tier)
    current = canonical_governance_tier(current_status)
    current_text = str(current_status or "").strip().lower()

    if not current_enabled:
        return "student", "revoked"

    if issued is None:
        if current is None:
            return "student", "unverified"
        return current, "current"

    if current is None:
        if current_text == "running":
            # The admitted run legitimately holds this row in ``running``;
            # that is execution state, not a maturity downgrade.
            return issued, "admission"
        return "student", "current_unverified"

    if _GOVERNANCE_TIER_RANK[current] < _GOVERNANCE_TIER_RANK[issued]:
        return current, "demoted"
    return issued, "admission"
