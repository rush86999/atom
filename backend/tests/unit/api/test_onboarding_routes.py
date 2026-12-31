"""
Unit Tests for Onboarding Routes

Tests user onboarding endpoints:
- POST /api/onboarding/update - Update onboarding status
- GET /api/onboarding/status - Get onboarding status
- Error cases: validation errors, missing fields, authentication

Target Coverage: 85%
Target Branch Coverage: 60%+
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from unittest.mock import Mock, patch, MagicMock
from datetime import datetime
from types import SimpleNamespace

from api import onboarding_routes
from core.models import User
from tests.factories.user_factory import UserFactory


def test_postgresql_onboarding_columns_use_idempotent_ddl(monkeypatch):
    engine = MagicMock()
    engine.dialect.name = "postgresql"
    connection = engine.begin.return_value.__enter__.return_value
    monkeypatch.setattr(onboarding_routes, "engine", engine)

    onboarding_routes._ensure_onboarding_columns()

    statements = [str(call.args[0]) for call in connection.execute.call_args_list]
    assert statements == [
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_completed BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_step VARCHAR DEFAULT 'welcome'",
    ]


# =============================================================================
# Test Fixtures
# =============================================================================

@pytest.fixture
def mock_db():
    """Mock database session."""
    db = MagicMock()
    db.commit = Mock()
    db.refresh = Mock()
    return db


@pytest.fixture
def mock_user():
    """Mock current user."""
    user = MagicMock(spec=User)
    user.id = "test-user-123"
    user.email = "test@example.com"
    user.onboarding_step = "welcome"
    user.onboarding_completed = False
    return user


@pytest.fixture
def client(mock_db, mock_user):
    """Test client with mocked dependencies using FastAPI dependency overrides."""
    from fastapi import FastAPI

    # Create a minimal FastAPI app with the router
    app = FastAPI()
    app.include_router(onboarding_routes.router)

    # Use FastAPI's dependency override mechanism
    app.dependency_overrides[onboarding_routes.get_db] = lambda: mock_db
    app.dependency_overrides[onboarding_routes.get_current_user] = lambda: mock_user

    yield TestClient(app)

    # Clean up overrides
    app.dependency_overrides = {}


# =============================================================================
# Test Update Onboarding Status
# =============================================================================

class TestUpdateOnboardingStatus:
    """Tests for POST /api/onboarding/update endpoint."""

    def test_update_onboarding_step(self, client, mock_db, mock_user):
        """Test updating onboarding step."""
        # Arrange: Prepare update data
        update_data = {
            "step": "profile_setup",
            "completed": None
        }

        # Act: Update onboarding step
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Verify step updated
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["onboarding_step"] == "profile_setup"
        assert data["data"]["onboarding_completed"] is False
        assert "updated successfully" in data["message"].lower()
        mock_db.commit.assert_called_once()
        mock_db.refresh.assert_called_once_with(mock_user)

    def test_update_onboarding_completed(self, client, mock_db, mock_user):
        """Test marking onboarding as completed."""
        # Arrange: Prepare completion data
        update_data = {
            "step": None,
            "completed": True
        }

        # Act: Mark onboarding as completed
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Verify completion status
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["onboarding_step"] == "welcome"
        assert data["data"]["onboarding_completed"] is True
        mock_db.commit.assert_called_once()
        mock_db.refresh.assert_called_once_with(mock_user)

    def test_update_both_step_and_completed(self, client, mock_db, mock_user):
        """Test updating both step and completion status."""
        # Arrange: Prepare update data with both fields
        update_data = {
            "step": "review_complete",
            "completed": True
        }

        # Act: Update both fields
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Verify both fields updated
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["onboarding_step"] == "review_complete"
        assert data["data"]["onboarding_completed"] is True
        mock_db.commit.assert_called_once()

    def test_update_onboarding_with_null_values(self, client, mock_db, mock_user):
        """Test updating with null values (no-op)."""
        # Arrange: Prepare update data with null values
        update_data = {
            "step": None,
            "completed": None
        }

        # Act: Send update with nulls
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Verify request succeeds (no-op)
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["onboarding_step"] == "welcome"
        assert data["data"]["onboarding_completed"] is False
        mock_db.commit.assert_called_once()

    def test_update_onboarding_empty_step(self, client, mock_db, mock_user):
        """Test updating onboarding with empty string step."""
        # Arrange: Prepare update data with empty step
        update_data = {
            "step": "",
            "completed": None
        }

        # Act: Update with empty step
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Verify empty string accepted
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["onboarding_step"] == ""

    def test_update_onboarding_various_steps(self, client, mock_db, mock_user):
        """Test updating through various onboarding steps."""
        # Test different onboarding steps
        steps = ["profile_setup", "workspace_setup", "team_setup", "integration_setup", "review_complete"]

        for step in steps:
            update_data = {"step": step, "completed": False}
            response = client.post("/api/onboarding/update", json=update_data)

            assert response.status_code == 200, f"Failed for step: {step}"
            data = response.json()
            assert data["data"]["onboarding_step"] == step

    def test_update_onboarding_with_extra_fields(self, client, mock_db, mock_user):
        """Test updating onboarding with extra unknown fields."""
        # Arrange: Extra fields not in schema (Pydantic will ignore them)
        update_data = {
            "step": "profile_setup",
            "completed": False,
            "extra_field": "should_be_ignored",
            "another_extra": 123
        }

        # Act: Update with extra fields
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Request succeeds (Pydantic ignores extra fields by default)
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["onboarding_step"] == "profile_setup"

    def test_update_onboarding_invalid_json(self, client, mock_db, mock_user):
        """Test updating with invalid JSON."""
        # Act: Send invalid JSON
        response = client.post(
            "/api/onboarding/update",
            data="invalid json",
            headers={"Content-Type": "application/json"}
        )

        # Assert: Verify validation error
        assert response.status_code == 422


# =============================================================================
# Test Get Onboarding Status
# =============================================================================

class TestGetOnboardingStatus:
    """Tests for GET /api/onboarding/status endpoint."""

    def test_get_onboarding_status_initial(self, client, mock_user):
        """Test getting initial onboarding status."""
        # Arrange: User at initial state
        mock_user.onboarding_step = "welcome"
        mock_user.onboarding_completed = False

        # Act: Get onboarding status
        response = client.get("/api/onboarding/status")

        # Assert: Verify initial status
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["onboarding_step"] == "welcome"
        assert data["data"]["onboarding_completed"] is False

    def test_get_onboarding_status_in_progress(self, client, mock_user):
        """Test getting onboarding status while in progress."""
        # Arrange: User in middle of onboarding
        mock_user.onboarding_step = "workspace_setup"
        mock_user.onboarding_completed = False

        # Act: Get onboarding status
        response = client.get("/api/onboarding/status")

        # Assert: Verify in-progress status
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["onboarding_step"] == "workspace_setup"
        assert data["data"]["onboarding_completed"] is False

    def test_get_onboarding_status_completed(self, client, mock_user):
        """Test getting onboarding status after completion."""
        # Arrange: User completed onboarding
        mock_user.onboarding_step = "review_complete"
        mock_user.onboarding_completed = True

        # Act: Get onboarding status
        response = client.get("/api/onboarding/status")

        # Assert: Verify completed status
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["onboarding_step"] == "review_complete"
        assert data["data"]["onboarding_completed"] is True

    def test_get_onboarding_status_multiple_calls(self, client, mock_user):
        """Test multiple status GET requests."""
        # Act: Get status multiple times
        for i in range(3):
            mock_user.onboarding_step = f"step_{i}"
            response = client.get("/api/onboarding/status")

            assert response.status_code == 200
            data = response.json()
            assert data["data"]["onboarding_step"] == f"step_{i}"

    def test_get_onboarding_status_no_db_call(self, client, mock_db):
        """Test that status GET doesn't make database calls."""
        # Act: Get status (should only use current_user from auth)
        response = client.get("/api/onboarding/status")

        # Assert: No database operations
        assert response.status_code == 200
        mock_db.commit.assert_not_called()
        mock_db.refresh.assert_not_called()


# =============================================================================
# Test Authentication and Authorization
# =============================================================================

class TestOnboardingAuthentication:
    """Tests for onboarding authentication requirements."""

    def test_update_status_requires_authentication(self, mock_db, mock_user):
        """Test that updating status requires authenticated user."""
        from fastapi import FastAPI
        from api import onboarding_routes

        # Create app without auth override
        app = FastAPI()
        app.include_router(onboarding_routes.router)
        app.dependency_overrides[onboarding_routes.get_db] = lambda: mock_db
        # Don't override get_current_user - should fail

        client = TestClient(app)
        update_data = {"step": "profile_setup"}

        # Act: Try to update without auth
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Unauthorized
        assert response.status_code == 401 or response.status_code == 403

    def test_get_status_requires_authentication(self, mock_db):
        """Test that getting status requires authenticated user."""
        from fastapi import FastAPI
        from api import onboarding_routes

        # Create app without auth override
        app = FastAPI()
        app.include_router(onboarding_routes.router)
        app.dependency_overrides[onboarding_routes.get_db] = lambda: mock_db
        # Don't override get_current_user - should fail

        client = TestClient(app)

        # Act: Try to get status without auth
        response = client.get("/api/onboarding/status")

        # Assert: Unauthorized
        assert response.status_code == 401 or response.status_code == 403


# =============================================================================
# Test Edge Cases and Error Handling
# =============================================================================

class TestOnboardingEdgeCases:
    """Tests for edge cases and error handling."""

    def test_update_with_special_characters_in_step(self, client, mock_db, mock_user):
        """Test updating step with special characters."""
        # Arrange: Step with special characters
        update_data = {
            "step": "step_with-special_ch@racters!",
            "completed": False
        }

        # Act: Update with special chars
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Accepted (API doesn't validate step names)
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["onboarding_step"] == "step_with-special_ch@racters!"

    def test_update_with_very_long_step_name(self, client, mock_db, mock_user):
        """Test updating with very long step name."""
        # Arrange: Very long step name
        long_step = "a" * 1000
        update_data = {"step": long_step, "completed": False}

        # Act: Update with long step
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Accepted (no length validation in API)
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["onboarding_step"] == long_step

    def test_update_with_unicode_step_name(self, client, mock_db, mock_user):
        """Test updating with Unicode characters in step."""
        # Arrange: Unicode step name
        update_data = {
            "step": "设置_个人资料",
            "completed": False
        }

        # Act: Update with Unicode
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Unicode accepted
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["onboarding_step"] == "设置_个人资料"

    def test_rapid_updates(self, client, mock_db, mock_user):
        """Test rapid consecutive updates."""
        # Act: Send multiple updates rapidly
        for i in range(10):
            update_data = {"step": f"step_{i}", "completed": i == 9}
            response = client.post("/api/onboarding/update", json=update_data)
            assert response.status_code == 200

        # Assert: Final state
        assert mock_user.onboarding_step == "step_9"
        assert mock_user.onboarding_completed is True

    def test_update_response_format(self, client, mock_user):
        """Test that response matches expected format."""
        # Act: Update onboarding
        update_data = {"step": "test_step", "completed": True}
        response = client.post("/api/onboarding/update", json=update_data)

        # Assert: Verify response structure
        assert response.status_code == 200
        data = response.json()
        assert "success" in data
        assert "data" in data
        assert "message" in data
        assert isinstance(data["success"], bool)
        assert isinstance(data["data"], dict)
        assert "onboarding_step" in data["data"]
        assert "onboarding_completed" in data["data"]
        assert isinstance(data["message"], str)

    def test_status_response_format(self, client):
        """Test that status response matches expected format."""
        # Act: Get status
        response = client.get("/api/onboarding/status")

        # Assert: Verify response structure
        assert response.status_code == 200
        data = response.json()
        assert "success" in data
        assert "data" in data
        assert isinstance(data["success"], bool)
        assert isinstance(data["data"], dict)
        assert "onboarding_step" in data["data"]
        assert "onboarding_completed" in data["data"]


# =============================================================================
# Test Branch Coverage
# =============================================================================

class TestOnboardingBranchCoverage:
    """Tests for branch coverage - testing all conditional paths."""

    def test_branch_step_is_not_none(self, client, mock_db, mock_user):
        """Test branch where step is not None."""
        update_data = {"step": "profile_setup", "completed": None}
        response = client.post("/api/onboarding/update", json=update_data)

        assert response.status_code == 200
        assert mock_user.onboarding_step == "profile_setup"

    def test_branch_step_is_none(self, client, mock_db, mock_user):
        """Test branch where step is None."""
        mock_user.onboarding_step = "original_step"
        update_data = {"step": None, "completed": True}
        response = client.post("/api/onboarding/update", json=update_data)

        assert response.status_code == 200
        # Step should not change when None
        assert mock_user.onboarding_step == "original_step"

    def test_branch_completed_is_not_none(self, client, mock_db, mock_user):
        """Test branch where completed is not None."""
        update_data = {"step": None, "completed": True}
        response = client.post("/api/onboarding/update", json=update_data)

        assert response.status_code == 200
        assert mock_user.onboarding_completed is True

    def test_branch_completed_is_none(self, client, mock_db, mock_user):
        """Test branch where completed is None."""
        mock_user.onboarding_completed = True
        update_data = {"step": "test", "completed": None}
        response = client.post("/api/onboarding/update", json=update_data)

        assert response.status_code == 200
        # Completed should not change when None
        assert mock_user.onboarding_completed is True

    def test_branch_both_fields_none(self, client, mock_db, mock_user):
        """Test branch where both step and completed are None."""
        update_data = {"step": None, "completed": None}
        response = client.post("/api/onboarding/update", json=update_data)

        assert response.status_code == 200
        # Database should still be committed (no-op but valid)

    def test_branch_both_fields_not_none(self, client, mock_db, mock_user):
        """Test branch where both step and completed are not None."""
        update_data = {"step": "final_step", "completed": True}
        response = client.post("/api/onboarding/update", json=update_data)

        assert response.status_code == 200
        assert mock_user.onboarding_step == "final_step"
        assert mock_user.onboarding_completed is True


# =============================================================================
# Test First Completed Result
# =============================================================================

def _completed_parameters(**assignment_overrides):
    assignment = {
        "status": "completed",
        "completion_criteria": ["Return a verified result"],
        "outcome": {"objective_met": True},
    }
    assignment.update(assignment_overrides)
    return {"task_lifecycle": {"assignment": assignment}}


def _scoped_user(**overrides):
    values = {
        "id": "user-1",
        "tenant_id": "tenant-1",
        "workspace_id": "workspace-1",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _default_profile_user(**overrides):
    """Authenticated user whose personal profile has NULL scope fields."""
    values = {
        "id": "user-1",
        "tenant_id": None,
        "workspace_id": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def goal_run_store(monkeypatch):
    """A real SQLite JSON GoalRun stand-in for the durable-source predicate."""
    from sqlalchemy import JSON, Column, Integer, String, create_engine
    from sqlalchemy.orm import declarative_base, sessionmaker
    import core.models

    base = declarative_base()

    class FakeGoalRun(base):
        __tablename__ = "goal_runs"

        id = Column(Integer, primary_key=True)
        created_by = Column(String, nullable=False)
        tenant_id = Column(String, nullable=False)
        workspace_id = Column(String, nullable=False)
        parameters = Column(JSON)
        status = Column(String)

    monkeypatch.setattr(core.models, "GoalRun", FakeGoalRun)
    engine = create_engine("sqlite:///:memory:")
    base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session, FakeGoalRun
    finally:
        session.close()


def _add_goal_run(session, model, parameters, **overrides):
    values = {
        "created_by": "user-1",
        "tenant_id": "tenant-1",
        "workspace_id": "workspace-1",
        "parameters": parameters,
        "status": "running",
    }
    values.update(overrides)
    session.add(model(**values))
    session.commit()


class TestFirstCompletedResult:
    """Tests for the additive verified-completion signal."""

    def test_completed_canonical_assignment_qualifies(self, goal_run_store):
        session, model = goal_run_store
        _add_goal_run(session, model, _completed_parameters())

        assert onboarding_routes._has_completed_first_result(
            session, _scoped_user()
        ) is True

    def test_domain_action_output_and_document_are_independent(self, goal_run_store):
        session, model = goal_run_store
        parameters = _completed_parameters(
            domain="research",
            action="summarize",
            output={"template": None, "document_id": None},
        )
        _add_goal_run(session, model, parameters)

        assert onboarding_routes._has_completed_first_result(
            session, _scoped_user()
        ) is True

    def test_assignment_completion_does_not_require_a_run_status(self, goal_run_store):
        session, model = goal_run_store
        _add_goal_run(session, model, _completed_parameters(), status="waiting")

        assert onboarding_routes._has_completed_first_result(
            session, _scoped_user()
        ) is True

    @pytest.mark.parametrize(
        "parameters",
        [
            _completed_parameters(status="waiting"),
            _completed_parameters(status="failed"),
            _completed_parameters(outcome={"objective_met": False}),
            _completed_parameters(outcome={"objective_met": "true"}),
            _completed_parameters(completion_criteria=None),
            _completed_parameters(completion_criteria=[]),
            _completed_parameters(completion_criteria={}),
            _completed_parameters(completion_criteria=""),
            _completed_parameters(completion_criteria=False),
            _completed_parameters(completion_criteria=0),
            {
                "task_lifecycle": {
                    "assignment": {
                        "status": "completed",
                        "outcome": {"objective_met": True},
                    }
                }
            },
        ],
    )
    def test_nonpassing_or_unverified_assignments_do_not_qualify(
        self, goal_run_store, parameters
    ):
        session, model = goal_run_store
        _add_goal_run(session, model, parameters)

        assert onboarding_routes._has_completed_first_result(
            session, _scoped_user()
        ) is False

    def test_outcome_completion_criteria_is_not_an_assignment_contract(
        self, goal_run_store
    ):
        """put_assignment records criteria on assignment, not inside outcome."""
        session, model = goal_run_store
        parameters = _completed_parameters()
        parameters["task_lifecycle"]["assignment"].pop("completion_criteria")
        parameters["task_lifecycle"]["assignment"]["outcome"][
            "completion_criteria"
        ] = ["Return a verified result"]
        _add_goal_run(session, model, parameters)

        assert onboarding_routes._has_completed_first_result(
            session, _scoped_user()
        ) is False

    @pytest.mark.parametrize(
        "user_overrides,run_overrides",
        [
            (
                {"tenant_id": None, "workspace_id": None},
                {"tenant_id": "default", "workspace_id": "default"},
            ),
            ({"tenant_id": None}, {"tenant_id": "default"}),
            ({"workspace_id": None}, {"workspace_id": "default"}),
        ],
    )
    def test_null_profile_fields_normalize_to_default_scope(
        self, goal_run_store, user_overrides, run_overrides
    ):
        session, model = goal_run_store
        _add_goal_run(session, model, _completed_parameters(), **run_overrides)

        assert onboarding_routes._has_completed_first_result(
            session, _scoped_user(**user_overrides)
        ) is True

    @pytest.mark.parametrize(
        "row_overrides",
        [
            {"created_by": "other-user"},
            {"tenant_id": "other-tenant"},
            {"workspace_id": "other-workspace"},
        ],
    )
    def test_null_profile_default_scope_stays_isolated(
        self, goal_run_store, row_overrides
    ):
        session, model = goal_run_store
        run_values = {"tenant_id": "default", "workspace_id": "default"}
        run_values.update(row_overrides)
        _add_goal_run(session, model, _completed_parameters(), **run_values)

        assert onboarding_routes._has_completed_first_result(
            session, _default_profile_user()
        ) is False

    def test_null_profile_does_not_borrow_a_nondefault_tenant_scope(
        self, goal_run_store
    ):
        session, model = goal_run_store
        _add_goal_run(
            session,
            model,
            _completed_parameters(),
            tenant_id="tenant-1",
            workspace_id="default",
        )

        assert onboarding_routes._has_completed_first_result(
            session, _default_profile_user()
        ) is False

    @pytest.mark.parametrize(
        "row_overrides",
        [
            {"created_by": "other-user"},
            {"tenant_id": "other-tenant"},
            {"workspace_id": "other-workspace"},
        ],
    )
    def test_cross_scope_runs_do_not_qualify(self, goal_run_store, row_overrides):
        session, model = goal_run_store
        _add_goal_run(session, model, _completed_parameters(), **row_overrides)

        assert onboarding_routes._has_completed_first_result(
            session, _scoped_user()
        ) is False

    def test_query_compiles_for_sqlite_and_postgresql(self, goal_run_store):
        from sqlalchemy import select
        from sqlalchemy.dialects import postgresql, sqlite

        class RecordingQuery:
            def __init__(self):
                self.conditions = []
                self.selected = ()

            def filter(self, *conditions):
                self.conditions.extend(conditions)
                return self

            def first(self):
                return None

        class RecordingDB:
            def __init__(self):
                self.recorded = RecordingQuery()

            def query(self, *selected):
                self.recorded.selected = selected
                return self.recorded

        db = RecordingDB()
        assert onboarding_routes._has_completed_first_result(
            db, _scoped_user()
        ) is False

        statement = select(*db.recorded.selected).where(*db.recorded.conditions)
        sqlite_compiled = statement.compile(dialect=sqlite.dialect())
        postgres_compiled = statement.compile(dialect=postgresql.dialect())

        def uses_lifecycle_path(compiled):
            if "task_lifecycle" in str(compiled):
                return True
            return any(
                "task_lifecycle" in str(value)
                for value in compiled.params.values()
            )

        assert uses_lifecycle_path(sqlite_compiled)
        assert uses_lifecycle_path(postgres_compiled)


class TestFirstCompletedResultProgress:
    """Tests for the field on GET /api/onboarding/progress."""

    @staticmethod
    def _install_progress_queries(db, *, has_execution, has_chat):
        from core.models import AgentExecution, AgentRegistry, ChatMessage

        def query_result(value):
            query = MagicMock()
            query.filter.return_value = query
            query.join.return_value = query
            query.first.return_value = value
            return query

        def query_for(model):
            if model is AgentRegistry.id:
                return query_result(object())
            if model is AgentExecution.id:
                return query_result(object() if has_execution else None)
            if model is ChatMessage.id:
                return query_result(object() if has_chat else None)
            return query_result(None)

        db.query.side_effect = query_for

    def test_signal_is_independent_of_provider(
        self, client, mock_db, monkeypatch
    ):
        monkeypatch.setattr(
            onboarding_routes, "_provider_configured", lambda *_args, **_kwargs: False
        )
        monkeypatch.setattr(
            onboarding_routes, "_has_completed_first_result", lambda db, user: True
        )

        response = client.get("/api/onboarding/progress")

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["provider_configured"] is False
        assert data["first_completed_result"] is True

    @pytest.mark.parametrize(
        "has_execution,has_chat",
        [(False, True), (True, False)],
    )
    def test_legacy_first_job_done_is_preserved_for_chat_and_failed_runs(
        self, client, mock_db, monkeypatch, has_execution, has_chat
    ):
        self._install_progress_queries(
            mock_db, has_execution=has_execution, has_chat=has_chat
        )
        monkeypatch.setattr(
            onboarding_routes, "_provider_configured", lambda *_args, **_kwargs: True
        )
        monkeypatch.setattr(
            onboarding_routes, "_has_completed_first_result", lambda db, user: False
        )

        response = client.get("/api/onboarding/progress")

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["first_job_done"] is True
        assert data["first_completed_result"] is False

    @staticmethod
    def _scoped_policy(*, allowed_providers=(), allowed_routes=None, mode="selected"):
        from core.llm.provider_policy import ProviderPolicy

        policy_kwargs = {}
        if allowed_routes is not None:
            policy_kwargs["allowed_routes"] = frozenset(allowed_routes)
        return ProviderPolicy(
            mode=mode,
            allowed_providers=frozenset(allowed_providers),
            error=None,
            **policy_kwargs,
        )

    @staticmethod
    def _local_route(
        *, provider_key, provider_id=None, supports_chat=True
    ):
        return {
            "provider_key": provider_key,
            "provider_id": provider_id if provider_id is not None else provider_key,
            "supports_chat": supports_chat,
        }

    @staticmethod
    def _ollama_manager(*entries):
        """Real core BYOKManager in memory: no disk refresh, no network.

        Each entry is ``(key_id, tenant_id, marker)`` and is stored as a real
        APIKey encrypted with a throwaway Fernet key, so the actual
        _find_stored_key/_entry_scope ownership rules are exercised.
        """
        from cryptography.fernet import Fernet

        from core.byok_endpoints import APIKey, BYOKManager

        key = Fernet.generate_key()
        fernet = Fernet(key)
        manager = BYOKManager.__new__(BYOKManager)
        manager.api_keys = {}
        manager.encryption_key = key.decode()
        manager._ensure_fresh_store = lambda: None
        manager.decrypt_calls = []
        for key_id, tenant_id, marker in entries:
            manager.api_keys[key_id] = APIKey(
                provider_id="ollama",
                key_name="default",
                encrypted_key=fernet.encrypt(marker.encode()).decode(),
                key_hash=f"hash-{key_id}",
                created_at=datetime.now(),
                environment="production",
                tenant_id=tenant_id,
            )
        decrypt_api_key = manager.decrypt_api_key

        def record_decrypt(encrypted_key):
            manager.decrypt_calls.append(encrypted_key)
            return decrypt_api_key(encrypted_key)

        manager.decrypt_api_key = record_decrypt
        return manager

    @staticmethod
    def _install_scoped_handler(
        monkeypatch,
        *,
        clients,
        policy,
        local_routes=None,
        byok_manager=None,
    ):
        import core.llm_service

        calls = []

        class FakeBYOKHandler:
            def __init__(
                self,
                workspace_id=None,
                tenant_id=None,
                db_session=None,
                discover_provider_models=True,
            ):
                calls.append(
                    {
                        "db_session": db_session,
                        "workspace_id": workspace_id,
                        "tenant_id": tenant_id,
                        "discover_provider_models": discover_provider_models,
                    }
                )
                self.workspace_id = workspace_id
                self.tenant_id = tenant_id
                self.clients = clients
                self.provider_policy = policy
                self._local_routes = {} if local_routes is None else local_routes
                self.byok_manager = byok_manager

        monkeypatch.setattr(core.llm_service, "BYOKHandler", FakeBYOKHandler)
        for name in (
            "ContinuousLearningService",
            "TokenCounter",
            "ContextValidator",
            "CognitiveClassifier",
        ):
            monkeypatch.setattr(
                core.llm_service,
                name,
                lambda *args, **kwargs: SimpleNamespace(),
                raising=False,
            )
        return calls

    def _provider_configured_signal(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_progress_queries(mock_db, has_execution=False, has_chat=True)
        monkeypatch.setattr(
            onboarding_routes, "_has_completed_first_result", lambda db, user: False
        )
        mock_user.id = "user-tenant-b"
        mock_user.tenant_id = "tenant-b"
        mock_user.workspace_id = "workspace-b"

        response = client.get("/api/onboarding/progress")

        assert response.status_code == 200
        return response.json()["data"]["provider_configured"]

    def test_unrelated_tenant_credential_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        calls = self._install_scoped_handler(
            monkeypatch,
            clients={},
            policy=self._scoped_policy(allowed_providers={"opencode-go"}),
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False
        assert calls == [
            {
                "db_session": mock_db,
                "workspace_id": "workspace-b",
                "tenant_id": "tenant-b",
                "discover_provider_models": False,
            }
        ]

    def test_disallowed_provider_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"openai": object()},
            policy=self._scoped_policy(allowed_providers={"opencode-go"}),
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_allowed_scoped_credential_is_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"opencode-go": object()},
            policy=self._scoped_policy(allowed_providers={"opencode-go"}),
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is True

    def test_bare_ollama_placeholder_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(mode="unset"),
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    @staticmethod
    def _install_unscoped_handler_service(monkeypatch):
        """Build the patched handler even when LLMService scope is empty.

        Isolates the saved-marker ownership rule from LLMService's own scope
        resolution for the unbound/bootstrap cases.
        """
        import core.llm_service

        class FakeLLMService:
            def __init__(self, **kwargs):
                self._handler = core.llm_service.BYOKHandler(
                    workspace_id=kwargs.get("workspace_id"),
                    tenant_id=kwargs.get("tenant_id"),
                    db_session=kwargs.get("db"),
                    discover_provider_models=kwargs.get(
                        "discover_provider_models", True
                    ),
                )

        monkeypatch.setattr(core.llm_service, "LLMService", FakeLLMService)

    def test_saved_wizard_ollama_marker_is_counted_for_selected_policy(
        self, client, mock_db, mock_user, monkeypatch
    ):
        key_id = "tenant_tenant-b_ollama_default_production"
        manager = self._ollama_manager(
            (key_id, "tenant-b", "ollama-local-no-key-required")
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(allowed_providers={"ollama"}),
            byok_manager=manager,
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is True
        entry = manager.api_keys[key_id]
        assert entry.usage_count == 0
        assert entry.last_used is None
        assert len(manager.decrypt_calls) == 1

    def test_saved_wizard_ollama_marker_is_counted_for_exact_chat_route(
        self, client, mock_db, mock_user, monkeypatch
    ):
        manager = self._ollama_manager(
            (
                "tenant_tenant-b_ollama_default_production",
                "tenant-b",
                "ollama-local-no-key-required",
            )
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(
                allowed_providers={"ollama"},
                allowed_routes={("ollama", "llama3.2:3b")},
            ),
            byok_manager=manager,
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is True
        assert len(manager.decrypt_calls) == 1

    def test_missing_wizard_ollama_marker_does_not_count_bare_client(
        self, client, mock_db, mock_user, monkeypatch
    ):
        manager = self._ollama_manager()
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(allowed_providers={"ollama"}),
            byok_manager=manager,
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False
        assert manager.decrypt_calls == []

    def test_wizard_ollama_marker_for_wrong_tenant_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        manager = self._ollama_manager(
            (
                "tenant_tenant-a_ollama_default_production",
                "tenant-a",
                "ollama-local-no-key-required",
            )
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(allowed_providers={"ollama"}),
            byok_manager=manager,
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False
        assert manager.decrypt_calls == []

    def test_global_ollama_marker_is_not_counted_for_explicit_tenant(
        self, client, mock_db, mock_user, monkeypatch
    ):
        manager = self._ollama_manager(
            ("ollama_default_production", None, "ollama-local-no-key-required")
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(allowed_providers={"ollama"}),
            byok_manager=manager,
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False
        assert manager.decrypt_calls == []

    def test_lookup_returning_other_scope_entry_fails_closed_without_decrypt(
        self, client, mock_db, mock_user, monkeypatch
    ):
        # The tenant-b id shape makes _find_stored_key return this object,
        # while its recorded owner is tenant-a: _entry_scope must veto it.
        manager = self._ollama_manager(
            (
                "tenant_tenant-b_ollama_default_production",
                "tenant-a",
                "ollama-local-no-key-required",
            )
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(allowed_providers={"ollama"}),
            byok_manager=manager,
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False
        assert manager.decrypt_calls == []

    def test_ordinary_unbound_user_is_refused_for_saved_ollama_marker(
        self, mock_db, monkeypatch
    ):
        manager = self._ollama_manager(
            ("ollama_default_production", None, "ollama-local-no-key-required"),
            (
                "tenant_default_ollama_default_production",
                "default",
                "ollama-local-no-key-required",
            ),
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(allowed_providers={"ollama"}),
            byok_manager=manager,
        )
        self._install_unscoped_handler_service(monkeypatch)
        user = MagicMock(spec=User)
        user.id = "user-unbound"
        user.email = "ordinary@example.com"
        user.tenant_id = None
        user.workspace_id = None

        assert onboarding_routes._provider_configured(mock_db, user) is False
        assert manager.decrypt_calls == []

    def test_bootstrap_default_owned_ollama_marker_is_counted(
        self, mock_db, monkeypatch
    ):
        from core.models import UserRole

        key_id = "tenant_default_ollama_default_production"
        manager = self._ollama_manager(
            (key_id, "default", "ollama-local-no-key-required")
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(allowed_providers={"ollama"}),
            byok_manager=manager,
        )
        self._install_unscoped_handler_service(monkeypatch)
        user = MagicMock(spec=User)
        user.id = "user-bootstrap"
        user.email = "admin@example.com"
        user.tenant_id = None
        user.workspace_id = None
        user.role = UserRole.WORKSPACE_ADMIN

        assert onboarding_routes._provider_configured(mock_db, user) is True
        entry = manager.api_keys[key_id]
        assert entry.usage_count == 0
        assert entry.last_used is None
        assert len(manager.decrypt_calls) == 1

    def test_wizard_ollama_marker_requires_allowed_ollama_policy(
        self, client, mock_db, mock_user, monkeypatch
    ):
        manager = self._ollama_manager(
            (
                "tenant_tenant-b_ollama_default_production",
                "tenant-b",
                "ollama-local-no-key-required",
            )
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(allowed_providers={"openai"}),
            byok_manager=manager,
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False
        assert manager.decrypt_calls == []

    @pytest.mark.parametrize(
        "allowed_routes",
        [
            frozenset(),
            {("ollama", "")},
            {("ollama", "  ")},
            {("ollama", "nomic-embed-text")},
            {("openai", "gpt-4o")},
        ],
    )
    def test_wizard_ollama_marker_requires_eligible_ollama_exact_route(
        self, client, mock_db, mock_user, monkeypatch, allowed_routes
    ):
        manager = self._ollama_manager(
            (
                "tenant_tenant-b_ollama_default_production",
                "tenant-b",
                "ollama-local-no-key-required",
            )
        )
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(
                allowed_providers={"ollama"},
                allowed_routes=allowed_routes,
            ),
            byok_manager=manager,
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False
        assert manager.decrypt_calls == []

    def test_non_chat_lux_client_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"lux": object()},
            policy=self._scoped_policy(mode="unset"),
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_hosted_exact_allowlist_matches_configured_provider_and_chat_id(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"openai": object()},
            policy=self._scoped_policy(
                allowed_providers={"openai"},
                allowed_routes={("openai", "gpt-4o")},
            ),
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is True

    def test_hosted_exact_allowlist_skips_unconfigured_provider(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"openai": object()},
            policy=self._scoped_policy(
                allowed_providers={"anthropic"},
                allowed_routes={("anthropic", "claude-3-5-sonnet")},
            ),
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_hosted_exact_allowlist_skips_invalid_chat_id(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"openai": object()},
            policy=self._scoped_policy(
                allowed_providers={"openai"},
                allowed_routes={("openai", "  ")},
            ),
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_explicit_allowed_registered_local_route_is_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"local_12345678": object()},
            policy=self._scoped_policy(
                allowed_providers={"local_12345678"},
                allowed_routes={("local_12345678", "llama3")},
            ),
            local_routes={
                "llama3": self._local_route(
                    provider_key="local_12345678",
                    provider_id="provider-uuid-1",
                )
            },
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is True

    def test_local_route_denied_for_other_model_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"local_12345678": object()},
            policy=self._scoped_policy(
                allowed_providers={"local_12345678"},
                allowed_routes={("local_12345678", "qwen2.5-coder:14b")},
            ),
            local_routes={
                "llama3": self._local_route(provider_key="local_12345678")
            },
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_local_route_uses_exact_runtime_provider_key_identity(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"local_12345678": object()},
            policy=self._scoped_policy(
                allowed_providers={"provider-uuid-1"},
                allowed_routes={("provider-uuid-1", "llama3")},
            ),
            local_routes={
                "llama3": self._local_route(
                    provider_key="local_12345678",
                    provider_id="provider-uuid-1",
                )
            },
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_unregistered_local_route_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={},
            policy=self._scoped_policy(
                allowed_providers={"local_deadbeef"},
                allowed_routes={("local_deadbeef", "llama3")},
            ),
            local_routes={
                "llama3": self._local_route(provider_key="local_deadbeef")
            },
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_bare_ollama_local_route_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"ollama": object()},
            policy=self._scoped_policy(
                mode="unset",
                allowed_providers={"ollama"},
                allowed_routes={("ollama", "llama3")},
            ),
            local_routes={
                "llama3": self._local_route(
                    provider_key="ollama", provider_id="ollama"
                )
            },
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_lux_local_route_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"lux": object()},
            policy=self._scoped_policy(
                mode="unset", allowed_providers={"lux"}
            ),
            local_routes={
                "lux-vision": self._local_route(
                    provider_key="lux", provider_id="lux"
                )
            },
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_audio_only_local_route_is_not_counted(
        self, client, mock_db, mock_user, monkeypatch
    ):
        self._install_scoped_handler(
            monkeypatch,
            clients={"local_12345678": object()},
            policy=self._scoped_policy(mode="unset"),
            local_routes={
                "whisper-local": self._local_route(
                    provider_key="local_12345678",
                    supports_chat=False,
                )
            },
        )

        configured = self._provider_configured_signal(
            client, mock_db, mock_user, monkeypatch
        )

        assert configured is False

    def test_tenant_only_scope_resolves_owned_workspace(
        self, mock_db, monkeypatch
    ):
        from core.models import Workspace

        workspace_query = MagicMock()
        workspace_query.filter.return_value = workspace_query
        workspace_query.all.return_value = [
            SimpleNamespace(id="workspace-owned")
        ]

        def query(model):
            if model is Workspace:
                return workspace_query
            return MagicMock()

        mock_db.query.side_effect = query
        calls = self._install_scoped_handler(
            monkeypatch,
            clients={"openai": object()},
            policy=self._scoped_policy(allowed_providers={"openai"}),
        )
        user = SimpleNamespace(
            id="user-1", tenant_id="tenant-b", workspace_id=None
        )

        assert (
            onboarding_routes._provider_configured(mock_db, user) is True
        )
        assert calls == [
            {
                "db_session": mock_db,
                "workspace_id": "workspace-owned",
                "tenant_id": "tenant-b",
                "discover_provider_models": False,
            }
        ]

    def test_tenant_only_ambiguous_scope_builds_no_handler(
        self, mock_db, monkeypatch
    ):
        from core.models import Workspace

        workspace_query = MagicMock()
        workspace_query.filter.return_value = workspace_query
        workspace_query.all.return_value = [
            SimpleNamespace(id="workspace-1"),
            SimpleNamespace(id="workspace-2"),
        ]

        def query(model):
            if model is Workspace:
                return workspace_query
            return MagicMock()

        mock_db.query.side_effect = query
        calls = self._install_scoped_handler(
            monkeypatch,
            clients={"openai": object()},
            policy=self._scoped_policy(allowed_providers={"openai"}),
        )
        user = SimpleNamespace(
            id="user-1", tenant_id="tenant-b", workspace_id=None
        )

        assert (
            onboarding_routes._provider_configured(mock_db, user) is False
        )
        assert calls == []


def test_provider_configured_real_byok_constructor_skips_discovery(monkeypatch):
    """Production-shape guard: the real BYOK constructor is built through
    LLMService with discovery disabled, while the default still discovers."""
    import sys

    import core.llm.byok_handler as byok_module
    import core.llm.provider_policy as provider_policy_module
    import core.llm_service as llm_service_module
    from core.llm.provider_policy import ProviderPolicy

    class EmptyQuery:
        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return []

    fake_session = MagicMock()
    fake_session.query.side_effect = lambda *args, **kwargs: EmptyQuery()
    session_ctx = MagicMock()
    session_ctx.__enter__.return_value = fake_session
    session_ctx.__exit__.return_value = False
    monkeypatch.setattr(
        byok_module, "get_db_session", lambda *args, **kwargs: session_ctx
    )

    class FakeBYOKManager:
        def get_api_key(self, provider_id, tenant_id=None):
            if provider_id == "openai":
                return "sk-test-openai-1234567890"
            return None

    monkeypatch.setattr(
        byok_module,
        "get_byok_manager",
        lambda *args, **kwargs: FakeBYOKManager(),
    )

    class FakeOpenAIClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(byok_module, "OpenAI", FakeOpenAIClient)
    monkeypatch.setattr(byok_module, "AsyncOpenAI", FakeOpenAIClient)
    monkeypatch.setattr(
        byok_module,
        "lux_config",
        SimpleNamespace(get_anthropic_key=lambda: None),
        raising=False,
    )
    monkeypatch.setattr(
        byok_module,
        "key_store_signature",
        lambda *args, **kwargs: "test-signature",
        raising=False,
    )
    pricing = SimpleNamespace(pricing_cache={})
    monkeypatch.setattr(
        byok_module, "get_pricing_fetcher", lambda *args, **kwargs: pricing
    )
    for name in (
        "CacheAwareRouter",
        "CognitiveTierService",
        "CognitiveClassifier",
        "get_provider_rate_tracker",
    ):
        monkeypatch.setattr(
            byok_module,
            name,
            lambda *args, **kwargs: SimpleNamespace(),
            raising=False,
        )

    import core.provider_health_monitor as health_module

    monkeypatch.setattr(
        health_module,
        "get_provider_health_monitor",
        lambda *args, **kwargs: SimpleNamespace(health_scores={}),
        raising=False,
    )
    selected = ProviderPolicy(
        mode="selected",
        allowed_providers=frozenset({"openai"}),
        source="env",
        revision="test",
    )
    monkeypatch.setattr(
        provider_policy_module,
        "resolve_provider_policy",
        lambda **kwargs: selected,
    )

    for name in (
        "_load_local_providers",
        "_seed_provider_auth_state",
        "_refresh_excluded_cache",
    ):
        monkeypatch.setattr(
            byok_module.BYOKHandler,
            name,
            lambda self, *args, **kwargs: None,
        )

    discovery_calls = []
    monkeypatch.setattr(
        byok_module.BYOKHandler,
        "_refresh_provider_catalog",
        lambda self, *args, **kwargs: discovery_calls.append(1) or {},
    )
    for name in (
        "ContinuousLearningService",
        "TokenCounter",
        "ContextValidator",
        "CognitiveClassifier",
    ):
        monkeypatch.setattr(
            llm_service_module,
            name,
            lambda *args, **kwargs: SimpleNamespace(),
            raising=False,
        )

    # Under pytest the constructor normally takes the pytest shortcut and
    # never reaches the discovery branch; exercise the production branch.
    monkeypatch.delitem(sys.modules, "pytest", raising=False)

    user = SimpleNamespace(
        id="user-1", tenant_id="tenant-1", workspace_id="workspace-1"
    )
    assert onboarding_routes._provider_configured(MagicMock(), user) is True
    assert discovery_calls == []

    byok_module.BYOKHandler(
        workspace_id="workspace-1",
        tenant_id="tenant-1",
        db_session=MagicMock(),
    )
    assert discovery_calls == [1]
