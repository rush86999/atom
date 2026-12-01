"""Pure planning material; existing canonical execution owns all authority/effects.

This module neither dispatches a model nor grants execution permission. The
caller must freeze phase material in the original durable coordination plan.
"""
from __future__ import annotations

from typing import Annotated
from pydantic import BaseModel, ConfigDict, StringConstraints

StrictText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, strict=True, min_length=1, max_length=2000),
]

class DynamicDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query_need: StrictText
    key_offer: StrictText


import uuid


def coordination_children(operation_id, agent_ids, *, dynamic=False) -> list[dict]:
    """Deterministic phase/identity precursor; caller must freeze it in the existing plan."""
    if not isinstance(operation_id, str) or operation_id == "":
        raise ValueError("operation_id must be a non-empty string")
    if not isinstance(agent_ids, (list, tuple)) or len(agent_ids) == 0:
        raise ValueError("agent_ids must be a non-empty roster")
    if type(dynamic) is not bool:
        raise ValueError("dynamic must be a boolean")
    seen = set()
    for identity in agent_ids:
        if not isinstance(identity, str) or identity == "":
            raise ValueError("identities must be non-empty strings")
        if identity in seen:
            raise ValueError("duplicate identity: %r" % (identity,))
        seen.add(identity)

    def entry(identity, index, phase=None):
        scope = "" if phase is None else phase + ":"
        item = {
            "agent_id": identity,
            "operation_id": str(uuid.uuid5(
                uuid.NAMESPACE_URL,
                operation_id + ":" + scope + str(index) + ":" + identity)),
            "execution_id": str(uuid.uuid5(
                uuid.NAMESPACE_URL,
                operation_id + ":" + scope + "execution:" + str(index) + ":" + identity)),
        }
        if phase is not None:
            item["phase"] = phase
        return item

    children = []
    if dynamic and len(agent_ids) > 1:
        children.extend(entry(i_, n, "descriptor") for n, i_ in enumerate(agent_ids))
        children.append(entry(agent_ids[0], 0, "topology"))
    children.extend(entry(i_, n) for n, i_ in enumerate(agent_ids))
    return children


def coordination_phase_for_child(child, binding):
    """Authenticate typed phase material against the frozen original child."""
    expected = child.get("phase")
    if expected is None:
        if "coordination_phase" in binding:
            raise ValueError("Ordinary child cannot acquire a planning phase")
        return None
    if expected not in ("descriptor", "topology") or binding.get("coordination_phase") != expected:
        raise ValueError("Original coordination phase changed")
    return expected
