from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from sqlalchemy import select
from core.models import WorkflowModelQualificationEvidence as Evidence
from core.llm.model_evidence_comparison import task_scope_digest

_BINDING_KEYS = frozenset({
    "tenant_id", "workspace_id", "workflow_id", "definition_digest",
    "classifier_step_id", "task_scope_digest", "rubric_version",
    "contract_version", "dataset_sha256",
})
_SCOPE_COLUMNS = (
    "tenant_id", "workspace_id", "workflow_id",
    "definition_digest", "classifier_step_id", "task_scope_digest",
)
_UNSET = object()


def select_workflow_evidence(
    db, *, binding, task_scope, now, min_accuracy, policy,
    load_candidate, evaluate_candidate,
):
    if not isinstance(binding, Mapping) or set(binding) != _BINDING_KEYS:
        raise ValueError("binding must contain exactly the required keys")
    if any(
        binding[k] is None or (isinstance(binding[k], str) and not binding[k].strip())
        for k in _BINDING_KEYS
    ):
        raise ValueError("binding values must be present")
    if not callable(load_candidate) or not callable(evaluate_candidate):
        raise TypeError("candidate hooks must be callable")

    allows = getattr(policy, "allows", None)
    if not callable(allows):
        raise TypeError("policy.allows must be callable")
    preferred = getattr(policy, "preferred", _UNSET)
    if preferred is _UNSET or (
        preferred is not None
        and (
            not isinstance(preferred, tuple)
            or len(preferred) != 2
            or not all(isinstance(x, str) and x for x in preferred)
        )
    ):
        raise ValueError("policy.preferred must be a (provider, model) tuple or None")
    revision = getattr(policy, "revision", _UNSET)
    if not isinstance(revision, str):
        raise ValueError("policy.revision is required")
    if revision == "" and getattr(policy, "source", None) == "default":
        revision = "installation-default"

    if task_scope_digest(task_scope) != binding["task_scope_digest"]:
        return {"allowed": False, "reason": "route_mismatch"}

    stmt = (
        select(Evidence.served_provider, Evidence.served_model)
        .where(*(getattr(Evidence, col) == binding[col] for col in _SCOPE_COLUMNS))
        .distinct()
        .order_by(Evidence.served_provider, Evidence.served_model)
        .limit(33)
    )
    pairs = db.execute(stmt).all()
    if not pairs or len(pairs) > 32:
        return {"allowed": False, "reason": "evidence_missing"}

    best = None
    best_key = None

    for pair in pairs:
        provider, model = pair[0], pair[1]
        if not isinstance(provider, str) or not provider:
            continue
        if not isinstance(model, str) or not model:
            continue
        if not allows(provider, model):
            continue

        expected = {**binding, "provider": provider, "model": model}
        row = load_candidate(db, expected, task_scope)
        if row is None or not isinstance(row, Mapping):
            continue
        if (
            row.get("dataset_sha256") != binding["dataset_sha256"]
            or row.get("provider") != provider
            or row.get("model") != model
            or not isinstance(row.get("served_route"), str)
            or not row.get("served_route").strip()
            or row.get("rubric_version") != binding["rubric_version"]
            or row.get("contract_version") != binding["contract_version"]
        ):
            continue

        evaluated = evaluate_candidate(
            row, expected, task_scope, now, None, False, min_accuracy
        )
        if not getattr(evaluated, "allowed", False):
            continue
        evidence_id = getattr(evaluated, "evidence_id", None)
        if evidence_id is None or evidence_id == "":
            continue

        accuracy = row.get("accuracy")
        if isinstance(accuracy, bool) or not isinstance(accuracy, (int, float, Decimal)):
            continue
        try:
            accuracy = Decimal(str(accuracy))
        except (InvalidOperation, ValueError):
            continue
        if not accuracy.is_finite():
            continue

        key = (
            -accuracy,
            0 if preferred == (provider, model) else 1,
            provider,
            model,
        )
        if best_key is None or key < best_key:
            best_key = key
            best = (
                evidence_id,
                provider,
                model,
                row.get("model_build"),
                row.get("served_route"),
            )

    if best is None:
        return {"allowed": False, "reason": "route_mismatch"}

    evidence_id, provider, model, model_build, served_route = best
    return {
        "allowed": True,
        "evidence_id": evidence_id,
        "provider": provider,
        "model": model,
        "model_build": model_build,
        "served_route": served_route,
        "policy_revision": revision,
    }
