from collections.abc import Mapping

_IDS = ("tenant_id", "workspace_id", "workflow_id",
        "definition_digest", "classifier_step_id")
_SCOPE_KEYS = {"task_policy", "decision_options", "subject_field"}

def _field(source, name):
    if isinstance(source, Mapping):
        return source.get(name)
    return getattr(source, name, None)

def _text(value):
    return isinstance(value, str) and bool(value.strip())

def _options(value):
    if not isinstance(value, (list, tuple)) or not value:
        return None
    if any(not _text(item) for item in value) or len(set(value)) != len(value):
        return None
    return list(value)

def _valid_scope(scope):
    if not isinstance(scope, dict) or set(scope) != _SCOPE_KEYS:
        return None
    policy, subject = scope.get("task_policy"), scope.get("subject_field")
    options = _options(scope.get("decision_options"))
    if not _text(policy) or not _text(subject) or options is None:
        return None
    return {"task_policy": policy, "decision_options": options,
            "subject_field": subject}

async def resolve_workflow_qualification_profile(binding, categories) -> dict | None:
    wanted = _options(categories)
    if wanted is None:
        return None
    expected = {name: _field(binding, name) for name in _IDS}
    if any(not _text(value) for value in expected.values()):
        return None
    try:
        from core.employee_benchmark_evidence import load_benchmark_registry
        registry = load_benchmark_registry()
    except Exception:
        return None
    if not isinstance(registry, dict):
        return None
    if registry.get("schema") != "atom-employee-benchmark-registry-1":
        return None
    profiles = registry.get("workflow_classifier_profiles", [])
    if not isinstance(profiles, list):
        return None
    matches = [entry for entry in profiles if isinstance(entry, dict) and
               all(_field(entry, name) == expected[name] for name in _IDS)]
    if len(matches) != 1:
        return None
    entry = matches[0]
    if entry.get("enabled") is not True or entry.get("disabled", False):
        return None
    if entry.get("status") in ("disabled", "inactive", "revoked"):
        return None
    scope = _valid_scope(entry.get("task_scope"))
    if scope is None or scope["decision_options"] != wanted:
        return None
    rubric = entry.get("rubric_version")
    contract = entry.get("contract_version")
    digest = entry.get("dataset_sha256")
    accuracy = entry.get("min_accuracy")
    if not _text(rubric) or not _text(contract):
        return None
    if (not isinstance(digest, str) or len(digest) != 64
            or any(ch not in "0123456789abcdef" for ch in digest)):
        return None
    if (isinstance(accuracy, bool) or not isinstance(accuracy, (int, float))
            or not 0 <= accuracy <= 1):
        return None
    return {
        "rubric_version": rubric,
        "contract_version": contract,
        "dataset_sha256": digest,
        "min_accuracy": accuracy,
        "task_scope": scope,
    }
