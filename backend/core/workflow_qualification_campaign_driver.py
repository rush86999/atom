import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

from core.database import get_db_session
from core.llm.graduation_route import is_concrete_model_build
from core.llm.provider_policy import resolve_provider_policy
from core.llm_service import get_llm_service
from core.workflow_engine import _classify_text_request
from core.workflow_qualification_campaign_persistence import complete_workflow_qualification_campaign
from core.workflow_qualification_profile import resolve_workflow_qualification_profile
from core.workflow_qualification_strict_adapter import qualified_classifier_response


async def run_campaign(
    *, binding, categories, dataset, provider, model, expected_build,
    campaign_id, execute=False, target_current=None,
):
    profile = await resolve_workflow_qualification_profile(binding, categories)
    cases = dataset.get("cases") if isinstance(dataset, dict) else None
    if profile is None or not isinstance(cases, list) or not 1 <= len(cases) <= 16:
        return {"status": "refused"}
    canonical = json.dumps(dataset, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(canonical).hexdigest()
    if digest != profile["dataset_sha256"]:
        return {"status": "refused"}
    if not is_concrete_model_build(expected_build):
        return {"status": "refused"}
    policy = resolve_provider_policy(
        workspace_id=binding["workspace_id"], tenant_id=binding["tenant_id"]
    )
    if not policy.allows(provider, model):
        return {"status": "refused"}
    if not execute:
        return {
            "status": "preview",
            "dataset_sha256": digest,
            "count": len(cases),
            "provider": provider,
            "model": model,
            "expected_build": expected_build,
        }

    revision = policy.revision

    async def get_current_profile(current_binding, current_categories):
        if target_current is not None and not await target_current():
            return None
        current = resolve_provider_policy(
            workspace_id=binding["workspace_id"], tenant_id=binding["tenant_id"]
        )
        if current.revision != revision or not current.allows(provider, model):
            return None
        return await resolve_workflow_qualification_profile(current_binding, current_categories)

    async def classify_case(*, text, categories, provider, model, expected_build):
        if await get_current_profile(binding, categories) != profile:
            return {"status": "refused"}
        messages, normalized_categories, error = _classify_text_request(
            {"text": text, "categories": categories}
        )
        if error or not messages:
            return {"status": "refused"}
        categories = normalized_categories
        with get_db_session() as db:
            service = get_llm_service(
                workspace_id=binding["workspace_id"],
                tenant_id=binding["tenant_id"],
                db=db,
            )
            return await qualified_classifier_response(
                service,
                prompt=messages[0]["content"],
                system_instruction=None,
                categories=tuple(categories),
                tenant_id=binding["tenant_id"],
                workspace_id=binding["workspace_id"],
                provider=provider,
                model=model,
                expected_build=expected_build,
                caller_deadline=time.monotonic() + 30,
            )

    result = await complete_workflow_qualification_campaign(
        trusted_campaign_id=campaign_id,
        binding=binding,
        profile=profile,
        dataset=dataset,
        provider=provider,
        model=model,
        expected_build=expected_build,
        classify_case=classify_case,
        get_current_profile=get_current_profile,
        utc_now=lambda: datetime.now(timezone.utc),
        expires_after=timedelta(days=1),
    )
    return {"status": "completed", **result} if result is not None else {"status": "refused"}
