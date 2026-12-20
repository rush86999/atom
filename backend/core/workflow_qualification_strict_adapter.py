import asyncio
import json
import time

from pydantic import BaseModel, ConfigDict
from core.llm import graduation_route, model_provenance


class _ClassifierAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str | None


def _failure(reason: str) -> dict:
    return {"success": False, "reason": reason}


def _parse_answer(answer) -> _ClassifierAnswer:
    if isinstance(answer, _ClassifierAnswer):
        return answer
    if isinstance(answer, str):
        return _ClassifierAnswer.model_validate_json(answer)
    if not isinstance(answer, dict) and callable(getattr(answer, "model_dump", None)):
        answer = answer.model_dump()
    return _ClassifierAnswer.model_validate(answer, from_attributes=True)


async def qualified_classifier_response(
    llm_service, *, prompt, system_instruction, categories: tuple[str, ...],
    tenant_id, workspace_id, provider, model, expected_build, caller_deadline=None,
) -> dict:
    remaining = None
    if caller_deadline is not None:
        remaining = caller_deadline - time.monotonic()
        if remaining <= 0:
            return _failure("deadline_exceeded")

    async def _invoke_once():
        response = await llm_service.generate_structured_response(
            prompt=prompt, system_instruction=system_instruction,
            response_model=_ClassifierAnswer, workspace_id=workspace_id,
            tenant_id=tenant_id, provider_model=(provider, model), strict_pin=True,
            single_attempt=True, max_tokens=160, allow_moa=False, cascade=False,
            disable_reasoning=True, temperature=0.0, task_type="planning",
        )
        answer = getattr(response, "answer", response)
        return answer, model_provenance.get_route_attribution()

    try:
        if remaining is None:
            answer, attribution = await _invoke_once()
        else:
            answer, attribution = await asyncio.wait_for(_invoke_once(), timeout=remaining)
    except asyncio.TimeoutError:
        return _failure("deadline_exceeded")
    except asyncio.CancelledError:
        raise
    except Exception:
        return _failure("generation_failed")

    try:
        if graduation_route.validate_served_identity((provider, model), attribution) != "verified":
            return _failure("route_unverified")
        if graduation_route.response_build_identity(attribution) != expected_build:
            return _failure("build_mismatch")
    except Exception:
        return _failure("route_validation_failed")

    try:
        parsed = _parse_answer(answer)
    except Exception:
        return _failure("invalid_response")
    if parsed.category is not None and parsed.category not in categories:
        return _failure("invalid_category")

    served_route = attribution["served_route"]
    return {
        "success": True, "content": json.dumps({"category": parsed.category}),
        "served_route": f"{served_route['provider']}/{served_route['model']}",
        "provider": provider, "model": model,
        "response_model_identity": "verified", "response_model_build": expected_build,
    }
