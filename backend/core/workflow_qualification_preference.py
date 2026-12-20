# NEW FILE: core/workflow_qualification_preference.py
"""Shared opt-in qualification preference for ai.classify_text steps.

Only top-level node config or legacy typed step top level is read.
``parameters`` is never inspected. Absent/False means ordinary.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

PREFERENCE_KEY = "require_qualified_model"
CLASSIFIER_TYPE = "ai.classify_text"


def _is_classifier(step: Dict[str, Any]) -> bool:
    service, action = step.get("service"), step.get("action")
    return (
        step.get("type") != "trigger"
        and isinstance(service, str)
        and isinstance(action, str)
        and (service.strip(), action.strip()) == ("ai", "classify_text")
    )


def project_qualified_model_preference(
    step: Dict[str, Any],
    node: Dict[str, Any],
) -> Dict[str, Any]:
    """Add the opt-in to an effective step only for a literal True classifier node."""
    if not _is_classifier(step) or node.get("type") == "trigger":
        return step
    config = node.get("config")
    if isinstance(config, dict) and config.get(PREFERENCE_KEY) is True:
        step[PREFERENCE_KEY] = True
    return step


def _read_preference(source: Dict[str, Any], *, classifier: bool, location: str) -> bool:
    if not classifier:
        if PREFERENCE_KEY in source:
            raise ValueError(
                f"{location}: {PREFERENCE_KEY} is only supported on "
                f"{CLASSIFIER_TYPE} node config or legacy {CLASSIFIER_TYPE} step top level"
            )
        return False
    if PREFERENCE_KEY not in source:
        return False
    value = source[PREFERENCE_KEY]
    if type(value) is not bool:
        raise ValueError(f"{location}: {PREFERENCE_KEY} must be a literal bool")
    return value


def _graph_preferences(nodes: Any) -> Dict[Any, bool]:
    preferences: Dict[Any, bool] = {}
    if not isinstance(nodes, list):
        return preferences
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        config = node.get("config", {})
        if not isinstance(config, dict):
            config = {}
        classifier = node.get("type") != "trigger" and _is_classifier(config)
        preference = _read_preference(
            config,
            classifier=classifier,
            location=f"graph node {node_id!r} config",
        )
        if classifier:
            preferences[node_id] = preference
    return preferences


def _explicit_step_preferences(steps: Any) -> List[Tuple[Any, bool]]:
    preferences: List[Tuple[Any, bool]] = []
    if not isinstance(steps, list):
        return preferences
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        classifier = _is_classifier(step)
        preference = _read_preference(
            step,
            classifier=classifier,
            location=f"explicit step[{index}] id={step.get('id')!r}",
        )
        preferences.append((step.get("id"), preference))
    return preferences


def validate_workflow_qualified_model_preferences(workflow: Dict[str, Any]) -> None:
    """Reject malformed/unsupported opt-ins and graph/step preference conflicts."""
    if not isinstance(workflow, dict):
        return

    nodes = workflow.get("nodes")
    steps = workflow.get("steps")
    graph_preferences = _graph_preferences(nodes)
    step_preferences = _explicit_step_preferences(steps)

    graph_provided = isinstance(nodes, list) and bool(nodes)
    steps_provided = isinstance(steps, list) and bool(steps)

    by_id: Dict[Any, List[bool]] = {}
    for step_id, preference in step_preferences:
        by_id.setdefault(step_id, []).append(preference)

    if graph_provided and steps_provided:
        for node_id, graph_preference in graph_preferences.items():
            matching = by_id.get(node_id, [])
            if graph_preference and (
                not matching or any(pref is not True for pref in matching)
            ):
                raise ValueError(
                    f"explicit step id={node_id!r}: {PREFERENCE_KEY} must match the "
                    f"opted-in saved graph classifier"
                )
            if not graph_preference and any(pref is True for pref in matching):
                raise ValueError(
                    f"explicit step id={node_id!r}: {PREFERENCE_KEY} disagrees with "
                    f"the saved graph classifier"
                )

    if graph_provided:
        for step_id, preference in step_preferences:
            if preference is True and step_id not in graph_preferences:
                raise ValueError(
                    f"explicit step id={step_id!r}: opted-in {CLASSIFIER_TYPE} step is "
                    f"missing from the provided graph"
                )
