"""Pure projector for manual workflow graph run receipts."""

import re
from datetime import datetime

from core.execution_state_manager import MANUAL_BRANCH_CONTEXT_KEY, MANUAL_GRAPH_CONTEXT_KEY
from core.llm.graduation_route import is_concrete_model_build
from core.workflow_engine import WorkflowEngine


def project_classifier_model_outcomes(steps, classifier_step_ids):
    outcomes = {}
    if not isinstance(steps, dict) or classifier_step_ids is None:
        return outcomes

    provider_pattern = r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}"
    model_pattern = r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}"

    for step_id in classifier_step_ids:
        step = steps.get(step_id)
        if not isinstance(step, dict) or step.get("status") != "COMPLETED":
            continue

        output = step.get("output")
        if not isinstance(output, dict):
            continue

        if (
            output.get("execution_method") != "service_registry"
            or output.get("service") != "ai"
            or output.get("action") != "classify_text"
            or output.get("status") != "success"
        ):
            continue

        result = output.get("result")
        if not isinstance(result, dict):
            continue
        if result.get("action") != "classify_text" or result.get("status") != "success":
            continue

        if result.get("response_model_identity") != "verified":
            continue

        provider = result.get("provider")
        model = result.get("model")
        if not isinstance(provider, str) or not isinstance(model, str):
            continue
        if re.fullmatch(provider_pattern, provider) is None:
            continue
        if re.fullmatch(model_pattern, model) is None:
            continue

        outcome = {"provider": provider, "model": model}
        model_build = result.get("response_model_build")
        if (
            isinstance(model_build, str)
            and re.fullmatch(model_pattern, model_build) is not None
            and is_concrete_model_build(model_build)
        ):
            outcome["model_build"] = model_build
        outcomes[step_id] = outcome

    return outcomes


def project_manual_graph_receipt(row, context, steps):
    if not isinstance(context, dict) or not isinstance(steps, dict):
        return None
    graph = context.get(MANUAL_GRAPH_CONTEXT_KEY)
    if not isinstance(graph, dict):
        return None
    if (graph.get("execution_id") != getattr(row, "execution_id", None)
            or graph.get("workflow_id") != getattr(row, "workflow_id", None)):
        return None
    digest = graph.get("definition_digest")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        return None

    status = str(row.status or "").lower()
    if (
        status not in {"completed", "partial"}
        or not isinstance(row.created_at, datetime)
        or not isinstance(row.completed_at, datetime)
        or row.completed_at < row.created_at
    ):
        return None

    nodes = graph.get("nodes")
    if (not isinstance(nodes, list) or not nodes or len(nodes) > 500
            or any(not isinstance(n, str) or not n for n in nodes)
            or len(set(nodes)) != len(nodes)):
        return None
    node_set = set(nodes)
    classifier_steps = graph.get("classifier_steps", [])
    if (not isinstance(classifier_steps, list)
            or len(classifier_steps) > len(nodes)
            or any(not isinstance(step_id, str) or step_id not in node_set
                   for step_id in classifier_steps)
            or len(set(classifier_steps)) != len(classifier_steps)):
        return None

    edges = graph.get("edges")
    if not isinstance(edges, list) or len(edges) > 2000:
        return None
    edge_by_ordinal = {}
    for edge in edges:
        ordinal = edge.get("ordinal") if isinstance(edge, dict) else None
        if (not isinstance(edge, dict) or type(ordinal) is not int
                or ordinal < 0 or ordinal >= len(edges)
                or ordinal in edge_by_ordinal):
            return None
        connection_id = edge.get("id")
        if connection_id is not None and (
                not isinstance(connection_id, str)):
            return None
        source, target = edge.get("source"), edge.get("target")
        if (not isinstance(source, str) or not isinstance(target, str)
                or source not in node_set or target not in node_set
                or not isinstance(edge.get("conditional"), bool)):
            return None
        edge_by_ordinal[ordinal] = edge

    step_status = dict.fromkeys(nodes, "PENDING")
    for step_id, step in steps.items():
        if step_id not in node_set or not isinstance(step, dict):
            return None
        step_status[step_id] = str(step.get("status") or "").upper()
        if step_status[step_id] not in {
            "COMPLETED", "PENDING", "FAILED", "CANCELLED", "SKIPPED",
        }:
            return None

    raw = context.get(MANUAL_BRANCH_CONTEXT_KEY)
    raw = [] if raw is None else raw
    if not isinstance(raw, list) or len(raw) > len(edges):
        return None
    decisions, seen = [], set()
    for decision in raw:
        if not isinstance(decision, dict):
            return None
        ordinal, outcome = decision.get("ordinal"), decision.get("outcome")
        if type(ordinal) is not int or ordinal in seen:
            return None
        edge = edge_by_ordinal.get(ordinal)
        if (edge is None or not edge["conditional"]
                or not isinstance(outcome, str)
                or outcome not in {"matched", "not_matched", "unavailable"}
                or edge["source"] not in steps
                or step_status[edge["source"]] != "COMPLETED"):
            return None
        seen.add(ordinal)
        decisions.append((ordinal, edge, outcome))
    decisions.sort(key=lambda item: item[0])

    if status == "completed" and any(value != "COMPLETED" for value in step_status.values()):
        adjacency = {}
        for edge in edges:
            adjacency.setdefault(edge["target"], []).append(edge)
        conditional_edges = {
            ordinal: edge for ordinal, edge in edge_by_ordinal.items()
            if edge["conditional"]
        }
        if not WorkflowEngine._prove_branch_completion(
            step_status,
            adjacency,
            {ordinal: outcome for ordinal, _, outcome in decisions},
            {id(edge): ordinal for ordinal, edge in conditional_edges.items()},
            conditional_edges,
        ):
            return None

    document = {
        "schema": "atom.workflow.graph-run-receipt.v1",
        "execution": {
            "execution_id": row.execution_id,
            "workflow_id": row.workflow_id,
            "status": status,
            "created_at": row.created_at.isoformat(),
            "completed_at": row.completed_at.isoformat(),
        },
        "workflow": {"workflow_id": row.workflow_id, "definition_digest": digest},
        "steps": [
            {"step_id": node, "status": step_status[node].lower()}
            for node in nodes if node in steps
        ],
        "branch_decisions": [
            {"ordinal": ordinal, "connection_id": edge["id"],
             "source": edge["source"], "target": edge["target"],
             "outcome": outcome}
            for ordinal, edge, outcome in decisions],
    }
    if model_outcomes := project_classifier_model_outcomes(steps, classifier_steps):
        document["model_outcomes"] = model_outcomes
    return document
