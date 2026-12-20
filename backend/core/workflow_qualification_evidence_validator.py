from collections import namedtuple
from collections.abc import Mapping
from datetime import datetime, timedelta
from core.llm.graduation_route import is_concrete_model_build
from core.llm.model_evidence_comparison import compare_model_evidence, task_scope_digest

CandidateDecision = namedtuple("CandidateDecision", "allowed reason evidence_id")

def _deny(reason): return CandidateDecision(False, reason, None)
def _text(v): return isinstance(v, str) and bool(v.strip())
def _utc(v): return isinstance(v, datetime) and v.tzinfo is not None and v.utcoffset() == timedelta(0)
def _field(obj, name): return obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)

def evaluate_campaign_candidate(row, expected, scope, now, observed_build, postflight,
                                min_accuracy, observed_provider=None, observed_model=None):
    if not isinstance(row, Mapping) or not isinstance(expected, Mapping):
        return _deny("invalid_input")
    keys = ("tenant_id", "workspace_id", "workflow_id", "definition_digest", "classifier_step_id", "provider", "model", "rubric_version", "contract_version")
    for key in keys:
        rv, ev = row.get(key), expected.get(key)
        if not _text(rv) or not _text(ev): return _deny(f"{key}_missing")
        if rv != ev: return _deny(f"{key}_mismatch")
    try:
        digest = task_scope_digest(scope)
    except Exception:
        return _deny("task_scope_digest_mismatch")
    if (not _text(digest) or row.get("task_scope_digest") != digest or
            ("task_scope_digest" in expected and expected["task_scope_digest"] != digest)):
        return _deny("task_scope_digest_mismatch")
    evidence_id = row.get("evidence_id")
    if not _text(evidence_id): return _deny("evidence_id_missing")
    model_build = row.get("model_build")
    if not _text(model_build): return _deny("model_build_missing")
    if not is_concrete_model_build(model_build): return _deny("model_build_alias")
    if "revoked_at" not in row: return _deny("missing_revoked_at")
    if row["revoked_at"] is not None: return _deny("model_revoked")
    if not _utc(now): return _deny("non_utc_now")
    observed_at, expires_at = row.get("observed_at"), row.get("expires_at")
    if not _utc(observed_at): return _deny("non_utc_observed_at")
    if not _utc(expires_at): return _deny("non_utc_expires_at")
    if observed_at > now: return _deny("observed_at_after_now")
    if expires_at <= now: return _deny("evidence_expired")
    if postflight:
        checks = (("observed_provider", observed_provider, expected["provider"]),
                  ("observed_model", observed_model, expected["model"]),
                  ("observed_build", observed_build, model_build))
        for name, actual, required in checks:
            if not _text(actual) or actual != required:
                return _deny(name + "_mismatch")
    try:
        result = compare_model_evidence(
            task_scope=scope, evidence=[row],
            candidates=[{"provider": expected["provider"], "model": expected["model"]}],
            now=now, min_accuracy=min_accuracy,
            rubric_version=expected["rubric_version"],
            contract_version=expected["contract_version"])
    except Exception:
        return _deny("comparison_error")
    outcome = _field(result, "outcome")
    if getattr(outcome, "value", outcome) != "compared": return _deny("not_compared")
    selected = _field(result, "selected")
    if not isinstance(selected, Mapping): return _deny("selected_missing")
    if selected.get("provider") != expected["provider"]: return _deny("selected_provider_mismatch")
    if selected.get("model") != expected["model"]: return _deny("selected_model_mismatch")
    evidence = selected.get("evidence")
    selected_id = _field(evidence, "evidence_id") if evidence is not None else None
    if not _text(selected_id): return _deny("selected_evidence_missing")
    if selected_id != evidence_id: return _deny("evidence_id_mismatch")
    return CandidateDecision(True, "ok", selected_id)
