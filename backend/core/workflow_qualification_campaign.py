import hashlib
import json
from datetime import datetime, timedelta
from numbers import Real
import core.llm.model_evidence_comparison
_BINDING = ("tenant_id", "workspace_id", "workflow_id", "definition_digest", "classifier_step_id")
_PROFILE = ("dataset_sha256", "rubric_version", "contract_version", "min_accuracy", "task_scope")
_REPLY = {"success", "content", "provider", "model", "response_model_identity", "response_model_build", "served_route"}
_MAX_TEXT = 10_000
def _bad(reason): return {"evidence": None, "reason": reason}
def _text(value):
    return isinstance(value, str) and bool(value.strip())
def _norm(value):
    return None if value is None else value.strip().casefold()
async def run_workflow_classifier_campaign(
    *, binding, profile, dataset, provider, model, expected_build,
    classify_case, get_current_profile, utc_now,
) -> dict:
    if not isinstance(binding, dict) or any(not _text(binding.get(k)) for k in _BINDING): return _bad("invalid_binding")
    if not isinstance(profile, dict) or any(k not in profile for k in _PROFILE): return _bad("invalid_profile")
    digest, rubric, contract = profile["dataset_sha256"], profile["rubric_version"], profile["contract_version"]
    minimum, scope = profile["min_accuracy"], profile["task_scope"]
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest): return _bad("invalid_profile")
    if not _text(rubric) or not _text(contract): return _bad("invalid_profile")
    if not isinstance(minimum, Real) or isinstance(minimum, bool) or not 0 <= minimum <= 1: return _bad("invalid_profile")
    try:
        scope_digest = core.llm.model_evidence_comparison.task_scope_digest(scope)
    except (TypeError, ValueError):
        return _bad("invalid_profile")
    categories = scope["decision_options"]
    if not _text(provider) or not _text(model) or not _text(expected_build): return _bad("invalid_arguments")
    if not isinstance(dataset, dict) or set(dataset) != {"cases"} or not isinstance(dataset["cases"], list): return _bad("invalid_dataset")
    raw_cases = dataset["cases"]
    if not 1 <= len(raw_cases) <= 16: return _bad("invalid_dataset")
    seen, represented = set(), set()
    for item in raw_cases:
        if not isinstance(item, dict) or set(item) != {"id", "text", "category"}: return _bad("invalid_dataset")
        case_id, raw_text, expected = item["id"], item["text"], item["category"]
        if not _text(case_id) or case_id in seen: return _bad("invalid_dataset")
        if not _text(raw_text) or len(raw_text) > _MAX_TEXT: return _bad("invalid_dataset")
        if expected is not None and (not isinstance(expected, str) or expected not in categories): return _bad("invalid_dataset")
        seen.add(case_id); represented.add(expected)
    if represented != set(categories) | {None}: return _bad("invalid_dataset")
    canonical = json.dumps(dataset, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(canonical).hexdigest() != digest: return _bad("dataset_digest_mismatch")
    route = f"{provider}/{model}"
    results, correct_count, ambiguous_ok = [], 0, True
    for item in raw_cases:
        try:
            reply = await classify_case(
                text=item["text"], categories=categories, provider=provider,
                model=model, expected_build=expected_build,
            )
        except Exception:
            return _bad("classifier_call_failed")
        if not isinstance(reply, dict) or set(reply) != _REPLY or reply["success"] is not True: return _bad("classifier_transport_invalid")
        if reply["provider"] != provider or reply["model"] != model or reply["served_route"] != route or reply["response_model_identity"] != "verified": return _bad("classifier_identity_invalid")
        if reply["response_model_build"] != expected_build: return _bad("classifier_build_mismatch")
        content = reply["content"]
        if not isinstance(content, str): return _bad("classifier_content_invalid")
        try:
            decoded = json.loads(content)
        except (TypeError, ValueError):
            return _bad("classifier_content_invalid")
        if not isinstance(decoded, dict) or set(decoded) != {"category"}: return _bad("classifier_content_invalid")
        observed = decoded["category"]
        if observed is not None and not isinstance(observed, str): return _bad("classifier_content_invalid")
        expected = item["category"]
        correct = _norm(observed) == _norm(expected)
        results.append({"id": item["id"], "correct": correct})
        if correct: correct_count += 1
        elif expected is None: ambiguous_ok = False
    try:
        current = await get_current_profile(binding, categories)
    except Exception:
        return _bad("profile_check_failed")
    if current != profile: return _bad("profile_changed")
    try:
        observed_at = utc_now()
    except Exception:
        return _bad("clock_invalid")
    if not isinstance(observed_at, datetime) or observed_at.tzinfo is None or observed_at.utcoffset() != timedelta(0): return _bad("clock_invalid")
    accuracy = correct_count / len(results)
    passed = bool(accuracy >= minimum and ambiguous_ok)
    evidence = {
        **{key: binding[key] for key in _BINDING},
        "task_scope_digest": scope_digest,
        "benchmark_dataset_digest": digest, "rubric_version": rubric,
        "contract_version": contract,
        "served_provider": provider, "served_route": route,
        "served_model": model, "served_model_build": expected_build,
        "observed_at": observed_at,
        "accuracy": accuracy,
        "passed": passed,
        "cases": results,
    }
    return {"evidence": evidence}
