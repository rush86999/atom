import hashlib
import inspect
import json
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from core.database import get_async_db_session
from core.llm.model_evidence_comparison import task_scope_digest
from core.models import WorkflowModelQualificationEvidence as Evidence
from core.workflow_qualification_campaign import run_workflow_classifier_campaign
from core.workflow_qualification_campaign_admission import claim_campaign, finalize_campaign

# INTERNAL ONLY: no public route; never accept caller-supplied score/evidence.
_NS = uuid.uuid5(uuid.NAMESPACE_URL, "atom/workflow-qualification-evidence")
_SCOPE = ("tenant_id", "workspace_id", "workflow_id", "definition_digest", "classifier_step_id", "task_scope_digest")
_VERSIONS = ("rubric_version", "contract_version")
_MISSING = object()
_ID_UUID = bool(getattr(Evidence.__table__.c.id.type, "as_uuid", False)) or getattr(Evidence.__table__.c.id.type, "python_type", None) is uuid.UUID

def _get(source, *names, default=_MISSING):
    for name in names:
        value = source.get(name, _MISSING) if isinstance(source, Mapping) else getattr(source, name, _MISSING)
        if value is not _MISSING:
            return value
    if default is not _MISSING:
        return default
    raise ValueError(f"missing {names[0]}")

def _text(value, name):
    if value is None or isinstance(value, bool) or not str(value).strip():
        raise ValueError(f"invalid {name}")
    return str(value)

def _utc(value, name):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime):
        raise ValueError(f"invalid {name}")
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).astimezone(timezone.utc)

def _versions(profile):
    return {k: _text(_get(profile, k), k) for k in _VERSIONS}

def _published(row, now):
    return _get(row, "passed") is True and _get(row, "revoked_at", default=None) is None and _utc(_get(row, "expires_at"), "expires_at") > now

def _same(stored, expected):
    def norm(v):
        if isinstance(v, datetime): return _utc(v, "row").isoformat()
        if v is None or isinstance(v, bool): return v
        return float(v) if isinstance(v, (int, float, Decimal)) else str(v)
    return all(norm(_get(stored, k)) == norm(v) for k, v in expected.items())

async def _expires_at(policy, observed_at):
    value = policy(observed_at) if callable(policy) else policy
    if inspect.isawaitable(value):
        value = await value
    if not isinstance(value, (datetime, timedelta)):
        raise ValueError("invalid ttl policy")
    expires_at = _utc(value, "expires_at") if isinstance(value, datetime) else observed_at + value
    if not timedelta(hours=1) <= expires_at - observed_at <= timedelta(days=30):
        raise ValueError("ttl outside 1 hour to 30 days")
    return expires_at

async def complete_workflow_qualification_campaign(
    *, trusted_campaign_id, binding, profile, dataset, provider, model,
    expected_build, classify_case, get_current_profile, utc_now, expires_after,
):
    if not isinstance(expires_after, timedelta) or not (
        timedelta(hours=1) <= expires_after <= timedelta(days=30)
    ):
        raise ValueError("ttl outside 1 hour to 30 days")
    scope = {k: _text(binding.get(k), k) for k in _SCOPE if k != "task_scope_digest"}
    scope["task_scope_digest"] = task_scope_digest(profile["task_scope"])
    versions = _versions(profile)
    digest = _text(profile.get("dataset_sha256"), "benchmark_dataset_digest")
    dataset_digest = hashlib.sha256(json.dumps(
        dataset, sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()
    if dataset_digest != digest:
        return None
    if await get_current_profile(binding, profile["task_scope"]["decision_options"]) != profile:
        return None
    provider_name = _text(provider, "served_provider")
    model_name = _text(model, "served_model")
    route = f"{provider_name}/{model_name}"
    identity = {**scope, **versions, "benchmark_dataset_digest": digest,
                "served_provider": provider_name, "served_route": route,
                "served_model": model_name, "served_model_build": _text(expected_build, "served_model_build")}
    payload = {"campaign": _text(trusted_campaign_id, "trusted_campaign_id"), **identity}
    stable = uuid.uuid5(_NS, json.dumps(payload, sort_keys=True, separators=(",", ":")))
    evidence_id = stable if _ID_UUID else stable.hex

    async with get_async_db_session() as session:
        existing = await session.get(Evidence, evidence_id)
    if existing is not None:
        if not _same(existing, {"id": evidence_id, **identity}):
            raise RuntimeError("existing evidence conflicts with trusted identity")
        return {"id": existing.id, "passed": _published(existing, _utc(utc_now(), "now"))}

    campaign_id = f"workflow-qualification:{stable.hex}"
    async with get_async_db_session() as session:
        claimed = await claim_campaign(
            session, campaign_id=campaign_id, identity=identity, now=_utc(utc_now(), "now"),
        )
    if not claimed:
        return None

    result = await run_workflow_classifier_campaign(
        binding=binding, profile=profile, dataset=dataset, provider=provider,
        model=model, expected_build=expected_build, classify_case=classify_case,
        get_current_profile=get_current_profile, utc_now=utc_now,
    )
    material = result.get("evidence") if isinstance(result, Mapping) else None
    if material is None:
        async with get_async_db_session() as session:
            await finalize_campaign(
                session, campaign_id=campaign_id, identity=identity,
                now=_utc(utc_now(), "now"), evidence_id=None, case_results=[],
            )
        return None
    for key, expected in identity.items():
        if _text(_get(material, key), key) != expected:
            raise ValueError(f"material {key} mismatch")
    accuracy, passed = _get(material, "accuracy"), _get(material, "passed")
    if (isinstance(accuracy, bool) or not isinstance(accuracy, (int, float, Decimal))
            or not isinstance(passed, bool) or not 0.0 <= float(accuracy) <= 1.0):
        raise ValueError("incomplete or invalid score")
    now = _utc(utc_now(), "now")
    observed_at = _utc(_get(material, "observed_at"), "observed_at")
    if observed_at > now:
        raise ValueError("observed_at is in the future")
    expires_at = await _expires_at(expires_after, observed_at)
    row = {**identity, "id": evidence_id, "observed_at": observed_at, "expires_at": expires_at,
           "accuracy": float(accuracy), "passed": passed, "revoked_at": None, "created_at": now}

    async with get_async_db_session() as session:
        fresh = await get_current_profile(binding, profile["task_scope"]["decision_options"])
        if fresh != profile:
            raise ValueError("profile changed before persistence")
        dialect = session.get_bind().dialect.name
        insert = sqlite_insert if dialect == "sqlite" else pg_insert if dialect == "postgresql" else None
        if insert is None:
            raise RuntimeError("unsupported database dialect")
        stmt = insert(Evidence.__table__).values(**row).on_conflict_do_nothing(index_elements=["id"])
        result = await session.execute(stmt)
        if result.rowcount == 1:
            stored_id, published = evidence_id, _published(row, now)
        elif result.rowcount == 0:
            stored = await session.get(Evidence, evidence_id)
            if stored is None or not _same(stored, {"id": evidence_id, **identity}):
                raise RuntimeError("conflicting evidence for id")
            stored_id, published = stored.id, _published(stored, now)
        else:
            raise RuntimeError("unexpected insert rowcount")
        await finalize_campaign(
            session, campaign_id=campaign_id, identity=identity, now=now,
            evidence_id=str(stored_id), case_results=material["cases"],
        )
    return {"id": stored_id, "passed": bool(published)}
