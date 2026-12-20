"""Join durable reviewer state, current evidence, and one simulated provider call."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from core.database import get_async_db_session, get_db_session
from core.llm.model_evidence_comparison import task_scope_digest
from core.llm.provider_policy import resolve_provider_policy
from core.models import HITLAction, WorkflowModelQualificationEvidence
from core.workflow_qualification_evidence_loader import load_workflow_candidate
from core.workflow_qualification_evidence_validator import evaluate_campaign_candidate
from core.workflow_qualification_recheck_activation import activate_recheck
from core.workflow_qualification_recheck_claim import claim_workflow_recheck
from core.workflow_qualification_runtime_assembly import run_workflow_qualification
from core.workflow_qualification_stored_selection import select_workflow_evidence
from tests.test_workflow_public_approval_flow import public_world
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews
from tests.test_workflow_qualification_disposition_probe import _fixture, _record

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("revocation", ["none", "before_call", "during_call"])
async def test_joined_recheck_model_dispatch(public_world, revocation):
    manager, paused, review_id = await _fixture(public_world)
    run_id = paused["execution_id"]
    scope_binding = {
        **paused["context"]["_atom_definition_binding"],
        "tenant_id": public_world["tenant_id"],
        "workspace_id": public_world["workspace_id"],
        "classifier_step_id": "classifier",
    }
    binding = {**scope_binding, "user_id": public_world["user"].id}
    digest = binding["definition_digest"]
    categories = ["Billing", "Scheduling"]
    task_scope = {
        "task_policy": "Classify or abstain.", "decision_options": categories,
        "subject_field": "message",
    }
    profile = {
        "rubric_version": "r1", "contract_version": "c1", "dataset_sha256": "b" * 64,
        "min_accuracy": 0.9, "task_scope": task_scope,
    }
    lookup = {
        **{k: v for k, v in scope_binding.items() if k != "execution_id"},
        "task_scope_digest": task_scope_digest(task_scope),
        **{k: profile[k] for k in ("rubric_version", "contract_version", "dataset_sha256")},
    }
    evidence_id = "recheck-fixture-" + run_id
    checkpoint = "gpt-4o-2024-08-06"
    now = datetime.now(timezone.utc)
    with get_db_session() as db:
        db.add(WorkflowModelQualificationEvidence(
            id=evidence_id, **{k: v for k, v in lookup.items() if k != "dataset_sha256"},
            benchmark_dataset_digest=profile["dataset_sha256"],
            served_provider="openai", served_route="openai/gpt-4o", served_model="gpt-4o",
            served_model_build=checkpoint, observed_at=now-timedelta(minutes=1),
            expires_at=now+timedelta(hours=1), accuracy=0.99, passed=True,
        ))
        db.commit()

    def revoke():
        with get_db_session() as db:
            db.get(WorkflowModelQualificationEvidence, evidence_id).revoked_at = datetime.now(timezone.utc)
            db.commit()

    async def model(**request):
        assert request["expected_build"] == checkpoint
        current = await manager.get_execution_state(run_id)
        assert current["context"]["_atom_qualification_active_recheck"]["dispatched"] is True
        if revocation == "during_call":
            revoke()
        return dict(
            success=True, content='{"category":"Billing"}', provider="openai", model="gpt-4o",
            response_model_identity="verified", response_model_build=checkpoint, served_route="openai/gpt-4o",
        )

    try:
        policy = resolve_provider_policy(
            workspace_id=binding["workspace_id"], tenant_id=binding["tenant_id"],
        )
        with get_db_session() as db:
            proof = select_workflow_evidence(
                db, binding=lookup, task_scope=task_scope, now=now, min_accuracy=profile["min_accuracy"],
                policy=policy, load_candidate=load_workflow_candidate, evaluate_candidate=evaluate_campaign_candidate,
            )
        assert proof["allowed"] is True
        proof["evidence_id"] = str(proof["evidence_id"])
        assert await _record(review_id, binding["user_id"], "recheck")
        decided = await manager.get_execution_state(run_id)
        async with get_async_db_session() as db:
            assert (await claim_workflow_recheck(
                db, execution_id=run_id, review_id=review_id, expected_version=decided["version"],
                current_definition_digest=digest, current_evidence=proof,
            ))["status"] == "claimed"
        claimed = await manager.get_execution_state(run_id)
        async with get_async_db_session() as db:
            assert await activate_recheck(
                db, execution_id=run_id, review_id=review_id, expected_version=claimed["version"],
                current_definition_digest=digest, current_evidence=proof,
            )
        await manager.update_step_status(run_id, "classifier", "RUNNING")
        if revocation == "before_call":
            revoke()

        call = AsyncMock(side_effect=model)
        result = await run_workflow_qualification(
            binding=binding, messages=[{"role": "user", "content": "Fictional request"}],
            categories=categories, resolve_profile=AsyncMock(return_value=profile),
            read_state=manager.get_execution_state, load_candidate=load_workflow_candidate,
            evaluate_candidate=evaluate_campaign_candidate, classify_once=call,
        )
        if revocation == "none":
            assert result.outcome.value == "COMPLETED"
            assert result.category == "Billing"
            from core.workflow_qualification_recheck_completion import complete_recheck_step

            before_completion = await manager.get_execution_state(run_id)
            from core.workflow_engine import WorkflowEngine, _service_success

            output = _service_success("ai", "classify_text", {
                "action": "classify_text", "status": "success",
                "result": {"category": "Billing", "matched": True},
                "provider": "openai", "model": "gpt-4o",
                "response_model_identity": "verified", "response_model_build": checkpoint,
            })

            async def complete(value):
                async with get_async_db_session() as db:
                    return await complete_recheck_step(
                        db, execution_id=run_id, expected_version=before_completion["version"],
                        step_id="classifier", output=value, now=datetime.now(timezone.utc),
                    )

            assert not await complete({
                **output, "result": {**output["result"], "response_model_build": "different-build"},
            })
            assert not await complete({**output, "service": "unrelated"})
            assert await manager.get_execution_state(run_id) == before_completion
            engine = WorkflowEngine()
            engine.state_manager = manager
            await engine._complete_dispatched_step(run_id, "classifier", output, before_completion)
            assert not await complete(output)
            finished = await manager.get_execution_state(run_id)
            assert finished["steps"]["classifier"]["status"] == "COMPLETED"
            assert finished["outputs"]["classifier"] == output
            assert "_atom_qualification_active_recheck" not in finished["context"]
            assert "Billing" not in str(finished["context"]["_atom_qualification_history"])
        else:
            assert result.outcome.value == "PAUSED" and result.category is None
            state = await manager.get_execution_state(run_id)
            assert state["status"] == "PAUSED"
            assert state["context"]["_atom_qualification_review"]["wait_generation"] == 2
            assert state["context"]["_atom_qualification_history"][-1]["recheck_status"] is (
                revocation == "during_call"
            )
            with get_db_session() as db:
                assert db.get(HITLAction, review_id).status == "approved"
                assert db.get(HITLAction, result.review_id).status == "pending"
        assert call.await_count == (0 if revocation == "before_call" else 1)
    finally:
        _clean_reviews(public_world)
        with get_db_session() as db:
            db.query(WorkflowModelQualificationEvidence).filter_by(id=evidence_id).delete()
            db.commit()
