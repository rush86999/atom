import pytest
from urllib.parse import quote

from core.llm.capability_profiles import parse_evidence_rows, get_profile
from core.models import LLMRoutingFeedback
from tests.test_assignment_routes import _awaiting_assignment, route_env  # noqa: F401


def _seed(env, *, accepted=True, provider="p", extra_rows=0):
    profile = get_profile("employee_adaptive_planning")
    run, _ = _awaiting_assignment(env)
    env["runs"].append_decision(run, {
        "kind": "employee_route",
        "stage": "employee_adaptation",
        "attempt_id": "att1",
        "routing_result_id": "gen1",
        "accepted": accepted,
        "response_identity": {"provider": provider, "model": "m"},
        "profile": {"name": profile.name, "version": profile.version},
    })
    for n in range(extra_rows + 1):
        env["db"].add(LLMRoutingFeedback(
            id=f"fb-{n + 1}",
            routing_result_id="gen1",
            tenant_id="tenant-1",
            task_type="employee_adaptation",
            model_id="m",
            success=True,
            quality_satisfied=True,
            cost_within_budget=True,
            prompt_features={
                "route_provider": "p",
                "workspace_id": "ws-1",
                "capability_profile": profile.name,
                "profile_version": profile.version,
                "business_outcome": "satisfied",
            },
        ))
    env["db"].commit()
    return run, profile


def _url(run):
    return f"/api/assignments/{quote(str(run), safe='')}/model-review"


def _get(env, run):
    return env["client"].get(_url(run), params={
        "attempt_id": "att1", "generation_id": "gen1"})


def _post(env, run, revision, action, reason):
    return env["client"].post(_url(run), json={
        "attempt_id": "att1",
        "generation_id": "gen1",
        "expected_revision": revision,
        "action": action,
        "reason": reason,
    })


def _ok(response):
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"revision", "history"}
    return body


def _row(env, row_id="fb-1"):
    env["db"].expire_all()
    return env["db"].get(LLMRoutingFeedback, row_id)


def _stats(rows, profile):
    result = parse_evidence_rows(
        [vars(row) for row in rows], profile,
        workspace_id="ws-1", tenant_id="tenant-1")
    return result["p/m"]


def _assert_evidence(env, profile, successes, failures):
    row = _row(env)
    assert row.id == "fb-1"
    assert row.routing_result_id == "gen1"
    stats = _stats([row], profile)
    assert stats["successes"] == successes
    assert stats["semantic_failures"] == failures
    return row


def _stable(row):
    return (
        row.success,
        row.quality_satisfied,
        row.cost_within_budget,
        {
            key: value
            for key, value in row.prompt_features.items()
            if key not in {"supervisor_assessments", "evaluation_revision"}
            and not isinstance(value, (dict, list))
        },
    )


def _entry_matches(actual, expected):
    return all(actual.get(key) == value for key, value in expected.items())


def test_model_review_flag_withdraw_receipt_and_evidence(route_env):
    env = route_env
    run, profile = _seed(env)
    baseline_row = _assert_evidence(env, profile, 1, 0)
    baseline = _stable(baseline_row)

    initial = _ok(_get(env, run))
    assert initial["history"] == []
    rev0 = initial["revision"]

    reason = "Incorrect policy answer"
    flagged = _ok(_post(env, run, rev0, "flag", reason))
    rev1 = rev0 + 1
    assert flagged["revision"] == rev1
    assert len(flagged["history"]) == 1
    entry = flagged["history"][0]
    assert entry["reviewer_id"] == "lead-1"
    assert entry["action"] == "flag"
    assert entry["reason"] == reason
    assert entry["revision"] == rev1
    assert entry["at"]
    _assert_evidence(env, profile, 0, 1)

    replay = _ok(_post(env, run, rev0, "flag", reason))
    assert replay == flagged

    for revision, action, text in (
        (rev0, "flag", "Different reason"),
        (rev0, "withdraw", reason),
        (rev1 + 7, "withdraw", reason),
    ):
        assert _post(env, run, revision, action, text).status_code == 409

    env["db"].expire_all()
    receipt = _ok(_get(env, run))
    assert receipt == flagged

    withdrawn = _ok(_post(env, run, rev1, "withdraw", "Restore baseline"))
    rev2 = rev1 + 1
    assert withdrawn["revision"] == rev2
    assert [e["action"] for e in withdrawn["history"]] == ["flag", "withdraw"]
    assert [e["revision"] for e in withdrawn["history"]] == [rev1, rev2]
    assert [e["reviewer_id"] for e in withdrawn["history"]] == [
        "lead-1", "lead-1"]
    assert _entry_matches(withdrawn["history"][0], entry)

    assert _ok(_post(env, run, rev1, "withdraw", "Restore baseline")) == withdrawn
    assert _post(env, run, rev1, "withdraw", "Another reason").status_code == 409
    assert _post(env, run, rev0, "flag", reason).status_code == 409

    restored = _assert_evidence(env, profile, 1, 0)
    assert _stable(restored) == baseline
    assert len(restored.prompt_features["supervisor_assessments"]) == 2

    env["db"].expire_all()
    final = _ok(_get(env, run))
    assert final == withdrawn
    assert len(final["history"]) == 2
    assert _entry_matches(final["history"][0], entry)


def test_model_review_refuses_ambiguous_row(route_env):
    run, _ = _seed(route_env, extra_rows=1)
    assert _post(route_env, run, 0, "flag", "Wrong row").status_code == 409


def test_model_review_refuses_mismatched_provider(route_env):
    run, _ = _seed(route_env, provider="other-provider")
    assert _post(route_env, run, 0, "flag", "Wrong provider").status_code == 409


def test_model_review_refuses_rejected_decision(route_env):
    run, _ = _seed(route_env, accepted=False)
    assert _post(route_env, run, 0, "flag", "Rejected route").status_code == 409


def test_model_review_refuses_member(route_env):
    env = route_env
    run, profile = _seed(env)
    env["current"]["user"] = env["users"]["member"]
    assert _post(env, run, 0, "flag", "Member flag").status_code == 403
    env["current"]["user"] = env["users"]["lead"]
    assert _ok(_get(env, run))["history"] == []
    _assert_evidence(env, profile, 1, 0)


@pytest.mark.parametrize(
    ("actor", "run", "expectation"),
    [
        pytest.param(
            {"id": "user-1", "tenant_id": None, "workspace_id": None},
            {
                "created_by": "user-1",
                "tenant_id": "default",
                "workspace_id": "default",
            },
            {"id": "user-1", "tenant_id": "default", "workspace_id": "default"},
            id="own-personal-defaults",
        ),
        pytest.param(
            {"id": "user-1", "tenant_id": "", "workspace_id": ""},
            {
                "created_by": "user-1",
                "tenant_id": "default",
                "workspace_id": "default",
            },
            {"id": "user-1", "tenant_id": "default", "workspace_id": "default"},
            id="own-personal-empty-defaults",
        ),
        pytest.param(
            {"id": "user-1", "tenant_id": None, "workspace_id": "workspace-1"},
            {
                "created_by": "user-1",
                "tenant_id": "default",
                "workspace_id": "default",
            },
            ValueError,
            id="mixed-ids-missing-tenant",
        ),
        pytest.param(
            {"id": "user-1", "tenant_id": "tenant-1", "workspace_id": None},
            {
                "created_by": "user-1",
                "tenant_id": "default",
                "workspace_id": "default",
            },
            ValueError,
            id="mixed-ids-missing-workspace",
        ),
        pytest.param(
            {"id": "user-1", "tenant_id": None, "workspace_id": None},
            {
                "created_by": "user-2",
                "tenant_id": "default",
                "workspace_id": "default",
            },
            ValueError,
            id="other-owner",
        ),
        pytest.param(
            {"id": "user-1", "tenant_id": None, "workspace_id": None},
            {
                "created_by": "user-1",
                "tenant_id": "tenant-1",
                "workspace_id": "default",
            },
            ValueError,
            id="non-default-tenant-run",
        ),
        pytest.param(
            {"id": "user-1", "tenant_id": None, "workspace_id": None},
            {
                "created_by": "user-1",
                "tenant_id": "default",
                "workspace_id": "workspace-1",
            },
            ValueError,
            id="non-default-workspace-run",
        ),
        pytest.param(
            {"id": "user-1", "tenant_id": "tenant-1", "workspace_id": "workspace-1"},
            {
                "created_by": "user-1",
                "tenant_id": "default",
                "workspace_id": "default",
            },
            "unchanged",
            id="ordinary-named-unchanged",
        ),
    ],
)
def test_model_review_actor(actor, run, expectation):
    from api.assignment_routes import _model_review_actor

    original_actor = dict(actor)
    original_run = dict(run)

    if expectation is ValueError:
        with pytest.raises(ValueError):
            _model_review_actor(actor, run)
    else:
        result = _model_review_actor(actor, run)
        if expectation == "unchanged":
            assert result is actor
        else:
            assert result is not actor
            assert result == expectation
            assert set(result) == {"id", "tenant_id", "workspace_id"}

    assert actor == original_actor
    assert run == original_run
