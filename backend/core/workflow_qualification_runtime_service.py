import math, re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

from core.workflow_qualification_runtime_gate import run_qualified_classifier

REFUSED = "REFUSED"
_PROFILE = {"rubric_version", "contract_version", "dataset_sha256", "min_accuracy", "task_scope"}
_SHA = re.compile(r"[0-9a-fA-F]{64}\Z")

@dataclass(frozen=True)
class QualificationResult:
    outcome: object
    category: object = None
    review_id: object = None
    reason: object = None
    provider: str | None = None
    model: str | None = None
    response_model_build: str | None = None

def _get(obj, name):
    return obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)

def _plain(v):
    if v is None or isinstance(v, (str, bool, int)): return True
    if isinstance(v, float): return math.isfinite(v)
    return ((isinstance(v, Mapping) and all(isinstance(k, str) and _plain(x) for k, x in v.items()))
            or (isinstance(v, (list, tuple)) and all(_plain(x) for x in v)))

def _valid_profile(p):
    try:
        if not isinstance(p, Mapping) or set(p) != _PROFILE: return False
        rv, cv, sha = (p[k] for k in ("rubric_version", "contract_version", "dataset_sha256"))
        acc, scope = p["min_accuracy"], p["task_scope"]
        return (all(isinstance(v, str) and v.strip() for v in (rv, cv))
                and isinstance(sha, str) and bool(_SHA.fullmatch(sha))
                and not isinstance(acc, bool) and isinstance(acc, (int, float))
                and math.isfinite(acc) and 0 <= acc <= 1
                and isinstance(scope, (str, Mapping, list, tuple)) and bool(scope)
                and not (isinstance(scope, str) and not scope.strip()) and _plain(scope))
    except Exception:
        return False

def _parse_messages(messages):
    try:
        if not isinstance(messages, list) or len(messages) not in (1, 2): return None
        if any(not isinstance(m, Mapping) or set(m) != {"role", "content"} for m in messages): return None
        if any(not isinstance(m["content"], str) or not m["content"].strip() for m in messages): return None
        roles = [m["role"] for m in messages]
        if roles == ["user"]: return None, messages[0]["content"]
        if roles == ["system", "user"]: return messages[0]["content"], messages[1]["content"]
        return None
    except Exception:
        return None

def _provenance(r):
    nested = _get(r, "provenance")
    src = r if nested is None else nested
    p, m, b = _get(src, "provider"), _get(src, "model"), _get(src, "response_model_build")
    if not (isinstance(p, str) and p.strip() and isinstance(m, str) and m.strip()): return None
    if b is not None and not (isinstance(b, str) and b.strip()): return None
    return p, m, b

async def evaluate_workflow_classifier_qualification(
    *, binding, messages, categories, resolve_profile, lookup, classify, pause
):
    parsed = _parse_messages(messages)
    if parsed is None: return QualificationResult(REFUSED)
    system_instruction, user_prompt = parsed
    profile = await resolve_profile(binding, categories)
    if profile is not None and (
        not _valid_profile(profile)
        or not isinstance(profile["task_scope"], Mapping)
        or profile["task_scope"].get("decision_options") != list(categories)
    ):
        return QualificationResult(REFUSED)
    captured = None

    async def selected_lookup(_binding, now):
        if profile is None:
            return None
        return await lookup(binding, profile, now)

    async def pinned_classify(**pinned):
        nonlocal captured
        call = {**pinned, "prompt": user_prompt, "system_instruction": system_instruction}
        response = await classify(**call)
        captured = _provenance(response)
        return response

    gate = await run_qualified_classifier(
        binding=binding, categories=categories, prompt=user_prompt, lookup=selected_lookup,
        classify=pinned_classify, pause=pause, utc_now=lambda: datetime.now(timezone.utc))
    outcome = _get(gate, "outcome")
    done = (str(getattr(outcome, "value", outcome)).lower() == "completed"
            or getattr(outcome, "name", "").lower() == "completed")
    provider, model, build = captured if done and captured is not None else (None, None, None)
    return QualificationResult(outcome, _get(gate, "category"), _get(gate, "review_id"),
                               _get(gate, "reason"), provider, model, build)
