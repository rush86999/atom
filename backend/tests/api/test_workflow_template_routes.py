"""
Unit tests for Workflow Template API Routes

Tests cover:
- Template creation
- Template listing (with filters)
- Template retrieval
- Template updates
- Template deletion
- Template instantiation
- Request/response validation
"""
import pytest
from datetime import datetime
from typing import Dict, Any
from unittest.mock import AsyncMock, MagicMock, Mock, patch
from fastapi.testclient import TestClient

import api.workflow_template_routes
from core.models import UserRole
from core.rbac_service import Permission, RBACService


# =============================================================================
# Test Fixtures
# =============================================================================

@pytest.fixture
def mock_db():
    """Mock database session."""
    db = MagicMock()
    db.query = MagicMock()
    db.add = Mock()
    db.commit = Mock()
    db.rollback = Mock()
    db.refresh = Mock()
    db.flush = Mock()
    db.delete = Mock()
    return db


@pytest.fixture
def mock_template_manager():
    """Mock workflow template manager."""
    manager = MagicMock()

    # Create mock template
    mock_template = MagicMock()
    mock_template.template_id = "tpl_123"
    mock_template.name = "Test Template"
    mock_template.description = "A test workflow template"
    mock_template.category = MagicMock()
    mock_template.category.value = "automation"
    mock_template.complexity = MagicMock()
    mock_template.complexity.value = "intermediate"
    mock_template.tags = ["test", "automation"]
    mock_template.usage_count = 0
    mock_template.rating = 0.0
    mock_template.is_featured = False
    mock_template.steps = []
    mock_template.dict.return_value = {
        "template_id": "tpl_123",
        "name": "Test Template",
        "description": "A test workflow template",
        "category": "automation",
        "complexity": "intermediate",
        "tags": ["test", "automation"],
        "steps": []
    }

    manager.create_template = MagicMock(return_value=mock_template)
    manager.get_template = MagicMock(return_value=mock_template)
    manager.list_templates = MagicMock(return_value=[])
    manager.update_template = MagicMock(return_value=mock_template)
    manager.create_workflow_from_template = MagicMock(return_value={
        "workflow_id": "wf_123",
        "status": "created"
    })
    manager.search_templates = MagicMock(return_value=[])

    return manager


@pytest.fixture(autouse=True)
def set_emergency_bypass(monkeypatch):
    """Set emergency bypass for governance in tests."""
    monkeypatch.setenv("EMERGENCY_GOVERNANCE_BYPASS", "true")


@pytest.fixture
def client(mock_template_manager):
    """Test client with mocked dependencies."""
    from fastapi import FastAPI
    from api.workflow_template_routes import router
    from core.auth import get_current_user

    # Create a test app with the router
    app = FastAPI()
    app.include_router(router)

    # Round 37: template mutations require auth and workflow:manage. Use an
    # admin so the pre-existing create/update/import success tests continue to
    # exercise the documented authorized path.
    test_user = MagicMock(id="test-user")
    test_user.role = UserRole.ADMIN
    app.dependency_overrides[get_current_user] = lambda: test_user

    # Mock the template manager directly
    # The route calls get_template_manager() (a factory), so the patch must
    # return the manager instance itself — not a lambda, which would make
    # `manager = get_template_manager()` bind the function and crash on
    # `.create_template` (AttributeError -> 500).
    with patch('api.workflow_template_routes.get_template_manager', return_value=mock_template_manager):
        yield TestClient(app)


@pytest.fixture
def client_for_role(mock_template_manager):
    """Factory for a client whose authenticated user has a specific role."""
    from fastapi import FastAPI
    from api.workflow_template_routes import router
    from core.auth import get_current_user

    with patch(
        'api.workflow_template_routes.get_template_manager',
        return_value=mock_template_manager,
    ):
        def _build(role):
            app = FastAPI()
            app.include_router(router)
            user = MagicMock(id=f"test-{role}")
            user.role = role
            app.dependency_overrides[get_current_user] = lambda: user
            return TestClient(app)

        yield _build


@pytest.fixture
def sample_template_id():
    """Sample template ID for testing."""
    return "tpl_123"


def _make_list_template(template_id: str, name: str):
    """Build a minimal template object shaped like the list endpoint input."""
    template = MagicMock()
    template.template_id = template_id
    template.name = name
    template.description = f"{name} description"
    template.category = MagicMock()
    template.category.value = "automation"
    template.complexity = MagicMock()
    template.complexity.value = "intermediate"
    template.tags = []
    template.usage_count = 0
    template.rating = 0.0
    template.is_featured = False
    template.steps = []
    return template


def _assert_create_decision(decision, *, payload, operation_id, manager):
    """Assert the create route crossed the verified decision boundary once."""
    decision.assert_called_once()
    args, kwargs = decision.call_args
    assert len(args) == 1
    assert args[0] is not None
    actor = kwargs.pop("actor")
    assert actor.id == "test-user"
    assert actor.role == UserRole.ADMIN
    assert kwargs == {
        "payload": payload,
        "operation_id": operation_id,
        "manager": manager,
    }
    manager.create_template.assert_not_called()
    return actor


def _assert_update_decision(decision, *, template_id, updates, operation_id, manager):
    """Assert the update route crossed the verified decision boundary once."""
    decision.assert_called_once()
    args, kwargs = decision.call_args
    assert len(args) == 1
    assert args[0] is not None
    actor = kwargs.pop("actor")
    assert actor.id == "test-user"
    assert actor.role == UserRole.ADMIN
    assert kwargs == {
        "template_id": template_id,
        "updates": updates,
        "operation_id": operation_id,
        "manager": manager,
    }
    manager.update_template.assert_not_called()
    return actor


def _native_execution_steps():
    """Valid native orchestrator shape (see execution.py admission tests)."""
    return [
        {"id": "start", "name": "Start", "step_type": "trigger"},
        {
            "id": "hold",
            "name": "Hold",
            "step_type": "delay",
            "parameters": {"duration": 0.05, "unit": "seconds"},
        },
    ]


def _install_native_execution_template(manager, template_id, workflow_id="wf_123"):
    """Give the mocked manager a native template plus its dispatch definition."""
    template = MagicMock()
    template.template_id = template_id
    template.name = "Native Execution Template"
    template.steps = _native_execution_steps()
    manager.get_template.return_value = template
    manager.create_workflow_from_template.return_value = {
        "workflow_id": workflow_id,
        "workflow_definition": {
            "name": "Native Execution",
            "steps": _native_execution_steps(),
        },
    }
    return template


# =============================================================================
# Template Creation Tests
# =============================================================================

class TestTemplateCreation:
    """Tests for template creation endpoint."""

    def test_create_template_basic(self, client, mock_template_manager):
        """Test creating basic template."""
        request = {
            "name": "Test Template",
            "description": "A test workflow template",
            "category": "automation",
            "complexity": "intermediate",
            "tags": ["test", "automation"],
            "steps": [
                {
                    "step_id": "step_1",
                    "name": "First Step",
                    "description": "Initialize",
                    "step_type": "agent_execution",
                    "parameters": {"agent_id": "agent_123"}
                }
            ]
        }
        expected_payload = {
            "name": "Test Template",
            "description": "A test workflow template",
            "category": "automation",
            "complexity": "intermediate",
            "tags": ["test", "automation"],
            "steps": [
                {
                    "step_id": "step_1",
                    "name": "First Step",
                    "description": "Initialize",
                    "step_type": "agent_execution",
                    "parameters": {"agent_id": "agent_123"},
                    "depends_on": [],
                }
            ],
        }
        result = {
            "status": "applied",
            "data": {
                "template_id": "tpl_created",
                "verification": {"status": "verified", "effect": "committed"},
            },
            "operation_id": "op-create-basic",
            "audit_id": "audit-create-basic",
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "template_id": "tpl_created",
            "message": "Template 'Test Template' created successfully",
            "verification": {"status": "verified", "effect": "committed"},
            "operation_id": "op-create-basic",
            "audit_id": "audit-create-basic",
        }
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_create_template_minimal(self, client, mock_template_manager):
        """Test creating template with minimal fields."""
        request = {
            "name": "Minimal Template",
            "description": "Minimal description",
            "steps": []
        }
        expected_payload = {
            "name": "Minimal Template",
            "description": "Minimal description",
            "category": "automation",
            "complexity": "intermediate",
            "tags": [],
            "steps": [],
        }
        result = {
            "status": "applied",
            "data": {"template_id": "tpl_minimal"},
            "operation_id": None,
            "audit_id": "audit-create-minimal",
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "template_id": "tpl_minimal",
            "message": "Template 'Minimal Template' created successfully",
            "verification": None,
            "operation_id": None,
            "audit_id": "audit-create-minimal",
        }
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_create_template_with_category(self, client, mock_template_manager):
        """Test creating template with category."""
        request = {
            "name": "Data Processing Template",
            "description": "Processes data",
            "category": "data_processing",
            "steps": []
        }
        expected_payload = {
            "name": "Data Processing Template",
            "description": "Processes data",
            "category": "data_processing",
            "complexity": "intermediate",
            "tags": [],
            "steps": [],
        }
        result = {
            "status": "applied",
            "data": {"template_id": "tpl_data_processing"},
            "operation_id": "op-create-category",
            "audit_id": "audit-create-category",
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "template_id": "tpl_data_processing",
            "message": "Template 'Data Processing Template' created successfully",
            "verification": None,
            "operation_id": "op-create-category",
            "audit_id": "audit-create-category",
        }
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_create_template_multiple_steps(self, client, mock_template_manager):
        """Test creating template with multiple steps."""
        request = {
            "name": "Multi-Step Template",
            "description": "Multiple steps",
            "steps": [
                {"step_id": "step_1", "name": "Step 1", "step_type": "agent_execution"},
                {"step_id": "step_2", "name": "Step 2", "step_type": "data_processing"},
                {"step_id": "step_3", "name": "Step 3", "step_type": "notification"}
            ]
        }
        expected_payload = {
            "name": "Multi-Step Template",
            "description": "Multiple steps",
            "category": "automation",
            "complexity": "intermediate",
            "tags": [],
            "steps": [
                {
                    "step_id": "step_1",
                    "name": "Step 1",
                    "description": "",
                    "step_type": "agent_execution",
                    "parameters": [],
                    "depends_on": [],
                },
                {
                    "step_id": "step_2",
                    "name": "Step 2",
                    "description": "",
                    "step_type": "data_processing",
                    "parameters": [],
                    "depends_on": [],
                },
                {
                    "step_id": "step_3",
                    "name": "Step 3",
                    "description": "",
                    "step_type": "notification",
                    "parameters": [],
                    "depends_on": [],
                },
            ],
        }
        result = {
            "status": "applied",
            "data": {
                "template_id": "tpl_multi",
                "verification": {"status": "verified", "effect": "committed"},
            },
            "operation_id": "op-create-multi",
            "audit_id": "audit-create-multi",
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "template_id": "tpl_multi",
            "message": "Template 'Multi-Step Template' created successfully",
            "verification": {"status": "verified", "effect": "committed"},
            "operation_id": "op-create-multi",
            "audit_id": "audit-create-multi",
        }
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_create_template_with_dependencies(self, client, mock_template_manager):
        """Test creating template with step dependencies."""
        request = {
            "name": "Template with Dependencies",
            "description": "Template with step dependencies",
            "steps": [
                {"step_id": "step_1", "name": "Step 1", "depends_on": []},
                {"step_id": "step_2", "name": "Step 2", "depends_on": ["step_1"]},
                {"step_id": "step_3", "name": "Step 3", "depends_on": ["step_1", "step_2"]}
            ]
        }
        expected_payload = {
            "name": "Template with Dependencies",
            "description": "Template with step dependencies",
            "category": "automation",
            "complexity": "intermediate",
            "tags": [],
            "steps": [
                {
                    "step_id": "step_1",
                    "name": "Step 1",
                    "description": "",
                    "step_type": "agent_execution",
                    "parameters": [],
                    "depends_on": [],
                },
                {
                    "step_id": "step_2",
                    "name": "Step 2",
                    "description": "",
                    "step_type": "agent_execution",
                    "parameters": [],
                    "depends_on": ["step_1"],
                },
                {
                    "step_id": "step_3",
                    "name": "Step 3",
                    "description": "",
                    "step_type": "agent_execution",
                    "parameters": [],
                    "depends_on": ["step_1", "step_2"],
                },
            ],
        }
        result = {
            "status": "applied",
            "data": {"template_id": "tpl_dependencies"},
            "operation_id": "op-create-dependencies",
            "audit_id": "audit-create-dependencies",
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "template_id": "tpl_dependencies",
            "message": "Template 'Template with Dependencies' created successfully",
            "verification": None,
            "operation_id": "op-create-dependencies",
            "audit_id": "audit-create-dependencies",
        }
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_create_template_error_handling(self, client, mock_template_manager):
        """Test error handling when template creation fails."""
        request = {
            "name": "Error Template",
            "description": "Should fail",
            "steps": []
        }
        expected_payload = {
            "name": "Error Template",
            "description": "Should fail",
            "category": "automation",
            "complexity": "intermediate",
            "tags": [],
            "steps": [],
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            side_effect=Exception("Database error"),
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 500
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )


# =============================================================================
# Template Listing Tests
# =============================================================================

class TestTemplateListing:
    """Tests for template listing endpoint."""

    def test_list_templates_all(self, client, mock_template_manager):
        """Test listing all templates."""
        mock_template1 = MagicMock()
        mock_template1.template_id = "tpl_1"
        mock_template1.name = "Template 1"
        mock_template1.category = MagicMock()
        mock_template1.category.value = "automation"
        mock_template1.complexity = MagicMock()
        mock_template1.complexity.value = "intermediate"
        mock_template1.tags = []
        mock_template1.usage_count = 0
        mock_template1.rating = 0.0
        mock_template1.is_featured = False
        mock_template1.steps = []

        mock_template2 = MagicMock()
        mock_template2.template_id = "tpl_2"
        mock_template2.name = "Template 2"
        mock_template2.category = MagicMock()
        mock_template2.category.value = "automation"
        mock_template2.complexity = MagicMock()
        mock_template2.complexity.value = "beginner"
        mock_template2.tags = []
        mock_template2.usage_count = 0
        mock_template2.rating = 0.0
        mock_template2.is_featured = False
        mock_template2.steps = []

        def model_dump():
            return {
                "template_id": mock_template2.template_id,
                "name": mock_template2.name,
                "category": mock_template2.category.value,
                "complexity": mock_template2.complexity.value,
                "tags": mock_template2.tags,
                "usage_count": mock_template2.usage_count,
                "rating": mock_template2.rating,
                "is_featured": mock_template2.is_featured,
                "steps": mock_template2.steps
            }

        mock_template1.model_dump = model_dump
        mock_template2.model_dump = model_dump

        mock_template_manager.list_templates.return_value = [mock_template1, mock_template2]

        response = client.get("/api/workflow-templates/")

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) == 2

    def test_list_templates_member_cannot_import(self, client_for_role, mock_template_manager):
        """Regular members can browse the list but cannot import to manage workflows."""
        mock_template_manager.list_templates.return_value = [
            _make_list_template("tpl_1", "Template 1"),
        ]

        response = client_for_role(UserRole.MEMBER).get("/api/workflow-templates/")

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert data[0]["can_import"] is False

    def test_list_templates_admin_can_import(self, client_for_role, mock_template_manager):
        """Admins retain workflow:manage and see import enabled."""
        mock_template_manager.list_templates.return_value = [
            _make_list_template("tpl_1", "Template 1"),
        ]

        response = client_for_role(UserRole.ADMIN).get("/api/workflow-templates/")

        assert response.status_code == 200
        data = response.json()
        assert data[0]["can_import"] is True

    def test_list_templates_can_import_computed_once_per_list(self, client_for_role, mock_template_manager):
        """The actor permission is evaluated once, not once per template."""
        mock_template_manager.list_templates.return_value = [
            _make_list_template("tpl_1", "Template 1"),
            _make_list_template("tpl_2", "Template 2"),
        ]

        with patch.object(RBACService, "check_permission", return_value=True) as check:
            response = client_for_role(UserRole.MEMBER).get("/api/workflow-templates/")

        assert response.status_code == 200
        manage_calls = [
            call_args for call_args in check.call_args_list
            if call_args[0][1] == Permission.WORKFLOW_MANAGE
        ]
        assert len(manage_calls) == 1
        assert all(item["can_import"] is True for item in response.json())

    def test_list_templates_with_category_filter(self, client, mock_template_manager):
        """Test listing templates filtered by category."""
        response = client.get("/api/workflow-templates/?category=automation")

        assert response.status_code == 200
        mock_template_manager.list_templates.assert_called_once()

    def test_list_templates_with_limit(self, client, mock_template_manager):
        """Test listing templates with limit."""
        response = client.get("/api/workflow-templates/?limit=10")

        assert response.status_code == 200

    def test_list_templates_empty(self, client, mock_template_manager):
        """Test listing templates when none exist."""
        mock_template_manager.list_templates.return_value = []

        response = client.get("/api/workflow-templates/")

        assert response.status_code == 200
        data = response.json()
        assert data == []

    def test_list_templates_invalid_category(self, client):
        """Test listing templates with invalid category."""
        response = client.get("/api/workflow-templates/?category=invalid_category")

        assert response.status_code == 422

    def test_list_templates_error_handling(self, client, mock_template_manager):
        """Test error handling when listing fails."""
        mock_template_manager.list_templates.side_effect = Exception("Server error")

        response = client.get("/api/workflow-templates/")

        assert response.status_code == 500


# =============================================================================
# Template Retrieval Tests
# =============================================================================

class TestTemplateRetrieval:
    """Tests for template retrieval endpoint."""

    def test_get_template_found(self, client, mock_template_manager, sample_template_id):
        """Test getting existing template."""
        mock_template = MagicMock()
        mock_template.template_id = sample_template_id
        mock_template.name = "Test Template"
        mock_template.description = "Test description"
        mock_template.dict.return_value = {
            "template_id": sample_template_id,
            "name": "Test Template",
            "description": "Test description"
        }

        mock_template_manager.get_template.return_value = mock_template

        response = client.get(f"/api/workflow-templates/{sample_template_id}")

        assert response.status_code == 200
        data = response.json()
        assert data["template_id"] == sample_template_id

    def test_get_template_not_found(self, client, mock_template_manager, sample_template_id):
        """Test getting non-existent template."""
        mock_template_manager.get_template.return_value = None

        response = client.get(f"/api/workflow-templates/{sample_template_id}")

        assert response.status_code == 404


# =============================================================================
# Template Update Tests
# =============================================================================

class TestTemplateUpdate:
    """Tests for template update endpoint."""

    def test_update_template_name(self, client, mock_template_manager, sample_template_id):
        """Test updating template name."""
        request = {
            "name": "Updated Name"
        }
        result = {
            "status": "applied",
            "data": {
                "template": {
                    "template_id": sample_template_id,
                    "name": "Updated Name",
                },
                "verification": {"status": "verified", "effect": "committed"},
            },
            "operation_id": "op-update-name",
            "audit_id": "audit-update-name",
        }

        with patch(
            "api.workflow_template_routes._update_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.put(
                f"/api/workflow-templates/{sample_template_id}", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "message": f"Template {sample_template_id} updated",
            "template": {
                "template_id": sample_template_id,
                "name": "Updated Name",
            },
            "verification": {"status": "verified", "effect": "committed"},
            "operation_id": "op-update-name",
            "audit_id": "audit-update-name",
        }
        _assert_update_decision(
            decision,
            template_id=sample_template_id,
            updates={"name": "Updated Name"},
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_update_template_description(self, client, mock_template_manager, sample_template_id):
        """Test updating template description."""
        request = {
            "description": "Updated description"
        }
        result = {
            "status": "applied",
            "data": {
                "template": {
                    "template_id": sample_template_id,
                    "description": "Updated description",
                },
            },
            "operation_id": None,
            "audit_id": "audit-update-description",
        }

        with patch(
            "api.workflow_template_routes._update_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.put(
                f"/api/workflow-templates/{sample_template_id}", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "message": f"Template {sample_template_id} updated",
            "template": {
                "template_id": sample_template_id,
                "description": "Updated description",
            },
            "verification": None,
            "operation_id": None,
            "audit_id": "audit-update-description",
        }
        _assert_update_decision(
            decision,
            template_id=sample_template_id,
            updates={"description": "Updated description"},
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_update_template_steps(self, client, mock_template_manager, sample_template_id):
        """Test updating template steps."""
        request = {
            "steps": [
                {"step_id": "new_step", "name": "New Step"}
            ]
        }
        expected_updates = {
            "steps": [{
                "id": "new_step",
                "name": "New Step",
                "description": "",
                "step_type": "action",
                "parameters": [],
                "depends_on": [],
                "condition": None,
            }]
        }
        result = {
            "status": "applied",
            "data": {"template": {
                "template_id": sample_template_id,
                "steps": expected_updates["steps"],
            }},
            "operation_id": "op-update-steps",
            "audit_id": "audit-update-steps",
        }

        with patch(
            "api.workflow_template_routes._update_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.put(
                f"/api/workflow-templates/{sample_template_id}", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "message": f"Template {sample_template_id} updated",
            "template": {
                "template_id": sample_template_id,
                "steps": expected_updates["steps"],
            },
            "verification": None,
            "operation_id": "op-update-steps",
            "audit_id": "audit-update-steps",
        }
        _assert_update_decision(
            decision,
            template_id=sample_template_id,
            updates=expected_updates,
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_update_template_tags(self, client, mock_template_manager, sample_template_id):
        """Test updating template tags."""
        request = {
            "tags": ["updated", "tags"]
        }
        result = {
            "status": "applied",
            "data": {"template": {
                "template_id": sample_template_id,
                "tags": ["updated", "tags"],
            }},
            "operation_id": "op-update-tags",
            "audit_id": "audit-update-tags",
        }

        with patch(
            "api.workflow_template_routes._update_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.put(
                f"/api/workflow-templates/{sample_template_id}", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "message": f"Template {sample_template_id} updated",
            "template": {
                "template_id": sample_template_id,
                "tags": ["updated", "tags"],
            },
            "verification": None,
            "operation_id": "op-update-tags",
            "audit_id": "audit-update-tags",
        }
        _assert_update_decision(
            decision,
            template_id=sample_template_id,
            updates={"tags": ["updated", "tags"]},
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_update_template_no_updates(self, client, sample_template_id):
        """Test updating template with no updates provided."""
        request = {}

        response = client.put(f"/api/workflow-templates/{sample_template_id}", json=request)

        assert response.status_code == 422

    def test_update_template_not_found(self, client, mock_template_manager, sample_template_id):
        """Test updating non-existent template."""
        request = {"name": "Updated Name"}

        with patch(
            "api.workflow_template_routes._update_workflow_template_decision",
            side_effect=ValueError("Template not found"),
        ) as decision:
            response = client.put(
                f"/api/workflow-templates/{sample_template_id}", json=request)

        assert response.status_code == 404
        _assert_update_decision(
            decision,
            template_id=sample_template_id,
            updates={"name": "Updated Name"},
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_update_template_error_handling(self, client, mock_template_manager, sample_template_id):
        """Test error handling when update fails."""
        request = {"name": "Updated Name"}

        with patch(
            "api.workflow_template_routes._update_workflow_template_decision",
            side_effect=Exception("Server error"),
        ) as decision:
            response = client.put(
                f"/api/workflow-templates/{sample_template_id}", json=request)

        assert response.status_code == 500
        _assert_update_decision(
            decision,
            template_id=sample_template_id,
            updates={"name": "Updated Name"},
            operation_id=None,
            manager=mock_template_manager,
        )


# =============================================================================
# Template Instantiation Tests
# =============================================================================

class TestTemplateInstantiation:
    """Tests for template instantiation endpoint."""

    def test_instantiate_template_basic(self, client, mock_template_manager, sample_template_id):
        """Test instantiating template with defaults."""
        request = {
            "workflow_name": "My Workflow"
        }

        mock_template_manager.create_workflow_from_template.return_value = {
            "workflow_id": "wf_123",
            "status": "created"
        }

        response = client.post(f"/api/workflow-templates/{sample_template_id}/instantiate", json=request)

        assert response.status_code == 200
        data = response.json()
        assert "workflow_id" in data
        mock_template_manager.create_workflow_from_template.assert_called_once()

    def test_instantiate_template_with_parameters(self, client, mock_template_manager, sample_template_id):
        """Test instantiating template with parameters."""
        request = {
            "workflow_name": "Parameterized Workflow",
            "parameters": {
                "api_key": "test_key",
                "max_records": 100
            }
        }

        response = client.post(f"/api/workflow-templates/{sample_template_id}/instantiate", json=request)

        assert response.status_code == 200

    def test_instantiate_template_with_customizations(self, client, mock_template_manager, sample_template_id):
        """Test instantiating template with customizations."""
        request = {
            "workflow_name": "Customized Workflow",
            "customizations": {
                "skip_validation": True,
                "async": True
            }
        }

        response = client.post(f"/api/workflow-templates/{sample_template_id}/instantiate", json=request)

        assert response.status_code == 200

    def test_instantiate_template_not_found(self, client, mock_template_manager, sample_template_id):
        """Test instantiating non-existent template."""
        mock_template_manager.create_workflow_from_template.side_effect = ValueError("Template not found")

        request = {"workflow_name": "Test Workflow"}

        response = client.post(f"/api/workflow-templates/{sample_template_id}/instantiate", json=request)

        assert response.status_code == 422

    def test_instantiate_template_error_handling(self, client, mock_template_manager, sample_template_id):
        """Test error handling when instantiation fails."""
        mock_template_manager.create_workflow_from_template.side_effect = Exception("Server error")

        request = {"workflow_name": "Test Workflow"}

        response = client.post(f"/api/workflow-templates/{sample_template_id}/instantiate", json=request)

        assert response.status_code == 500


# =============================================================================
# Template Search Tests
# =============================================================================

class TestTemplateSearch:
    """Tests for template search endpoint."""

    def test_search_templates_basic(self, client, mock_template_manager):
        """Test basic template search."""
        mock_template = MagicMock()
        mock_template.template_id = "tpl_1"
        mock_template.name = "Automation Template"
        mock_template.description = "Automates workflows"
        mock_template.category = MagicMock()
        mock_template.category.value = "automation"
        mock_template.tags = ["automation", "workflow"]

        mock_template_manager.search_templates.return_value = [mock_template]

        response = client.get("/api/workflow-templates/search?query=automation")

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) == 1

    def test_search_templates_with_limit(self, client, mock_template_manager):
        """Test search with limit parameter."""
        response = client.get("/api/workflow-templates/search?query=test&limit=5")

        assert response.status_code == 200
        mock_template_manager.search_templates.assert_called_once()

    def test_search_templates_empty_results(self, client, mock_template_manager):
        """Test search with no results."""
        mock_template_manager.search_templates.return_value = []

        response = client.get("/api/workflow-templates/search?query=nonexistent")

        assert response.status_code == 200
        data = response.json()
        assert data == []


# =============================================================================
# Template Execution Tests
# =============================================================================

class TestTemplateExecution:
    """Tests for template execution endpoint."""

    def test_execute_template_basic(self, client, mock_template_manager, sample_template_id):
        """Test executing a native template with basic parameters."""
        _install_native_execution_template(
            mock_template_manager, sample_template_id)

        mock_orchestrator = MagicMock()
        mock_context = MagicMock()
        mock_context.workflow_id = "wf_123"
        mock_context.status = MagicMock()
        mock_context.status.value = "running"

        mock_orchestrator.execute_workflow = AsyncMock(return_value=mock_context)

        with patch(
            'advanced_workflow_orchestrator.get_orchestrator',
            return_value=mock_orchestrator,
        ), patch(
            'api.workflow_template_routes.require_workflow_executor_definition',
            new=AsyncMock(return_value=None),
        ):
            response = client.post(
                f"/api/workflow-templates/{sample_template_id}/execute",
                json={"param1": "value1"},
            )

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "execution_id": "wf_123",
            "workflow_status": "running",
            "message": "Workflow executed. Status: running",
        }

        mock_orchestrator.register_workflow.assert_called_once()
        mock_orchestrator.execute_workflow.assert_awaited_once()
        args, kwargs = mock_orchestrator.execute_workflow.await_args
        assert args == ("wf_123",)
        assert kwargs["input_data"] == {"param1": "value1"}
        execution_context = kwargs["execution_context"]
        assert execution_context["source"] == "visual_builder"
        assert execution_context["agent_id"] is None
        assert execution_context["user_id"] == "test-user"
        assert "tenant_id" in execution_context

        mock_template_manager.create_workflow_from_template.assert_called_once()
        create_kwargs = mock_template_manager.create_workflow_from_template.call_args.kwargs
        assert create_kwargs["template_id"] == sample_template_id
        assert create_kwargs["workflow_name"] == (
            f"Execution of {sample_template_id}")
        assert create_kwargs["template_parameters"] == {"param1": "value1"}
        assert create_kwargs["record_usage"] is False
        assert create_kwargs["selected_template"] is not None
        mock_template_manager.record_template_usage.assert_called_once()

    def test_execute_template_not_found(self, client, mock_template_manager, sample_template_id):
        """Test executing non-existent template."""
        mock_template_manager.create_workflow_from_template.side_effect = ValueError("Template not found")

        response = client.post(f"/api/workflow-templates/{sample_template_id}/execute")

        assert response.status_code == 404


# =============================================================================
# Request Validation Tests
# =============================================================================

class TestRequestValidation:
    """Tests for request validation."""

    def test_create_template_missing_name(self, client):
        """Test create template fails without name."""
        request = {
            "description": "No name provided"
        }

        response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 422

    def test_create_template_missing_description(self, client):
        """Test create template fails without description."""
        request = {
            "name": "Template without description"
        }

        response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 422

    def test_instantiate_template_missing_workflow_name(self, client, sample_template_id):
        """Test instantiate template fails without workflow name."""
        request = {}

        response = client.post(f"/api/workflow-templates/{sample_template_id}/instantiate", json=request)

        assert response.status_code == 422


# =============================================================================
# Template Creation Error Paths Tests (Enhanced Coverage)
# =============================================================================

class TestTemplateCreationErrorPaths:
    """Tests for template creation error paths and edge cases."""

    def test_create_template_duplicate_name(self, client, mock_template_manager):
        """Test a duplicate-name decision error is surfaced by the route."""
        request = {
            "name": "Duplicate Template",
            "description": "Should fail",
            "steps": []
        }
        expected_payload = {
            "name": "Duplicate Template",
            "description": "Should fail",
            "category": "automation",
            "complexity": "intermediate",
            "tags": [],
            "steps": [],
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            side_effect=ValueError("Template with this name already exists"),
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        # Should return 500 with error details
        assert response.status_code == 500
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_create_template_invalid_complexity(self, client):
        """Test creating template with invalid complexity value returns 422."""
        # FastAPI validates enums at the Pydantic level
        request = {
            "name": "Invalid Complexity Template",
            "description": "Invalid complexity",
            "complexity": "invalid_level",
            "steps": []
        }

        response = client.post("/api/workflow-templates/", json=request)

        # Pydantic validation error
        assert response.status_code == 422

    def test_create_template_invalid_category(self, client):
        """Test creating template with invalid category returns 422."""
        request = {
            "name": "Invalid Category Template",
            "description": "Invalid category",
            "category": "invalid_category",
            "steps": []
        }

        response = client.post("/api/workflow-templates/", json=request)

        # Pydantic validation error
        assert response.status_code == 422

    def test_create_template_service_error(self, client, mock_template_manager):
        """Test decision-service exception returns 500."""
        request = {
            "name": "Error Template",
            "description": "Should fail with service error",
            "steps": []
        }
        expected_payload = {
            "name": "Error Template",
            "description": "Should fail with service error",
            "category": "automation",
            "complexity": "intermediate",
            "tags": [],
            "steps": [],
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            side_effect=Exception("Service unavailable"),
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 500
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )

    def test_create_template_empty_steps(self, client, mock_template_manager):
        """Test creating template with empty steps list succeeds."""
        request = {
            "name": "Empty Steps Template",
            "description": "Template with no steps",
            "steps": []
        }
        expected_payload = {
            "name": "Empty Steps Template",
            "description": "Template with no steps",
            "category": "automation",
            "complexity": "intermediate",
            "tags": [],
            "steps": [],
        }
        result = {
            "status": "applied",
            "data": {
                "template_id": "tpl_empty",
                "verification": {"status": "verified", "effect": "committed"},
            },
            "operation_id": "op-create-empty",
            "audit_id": "audit-create-empty",
        }

        with patch(
            "api.workflow_template_routes._create_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.post("/api/workflow-templates/", json=request)

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "template_id": "tpl_empty",
            "message": "Template 'Empty Steps Template' created successfully",
            "verification": {"status": "verified", "effect": "committed"},
            "operation_id": "op-create-empty",
            "audit_id": "audit-create-empty",
        }
        _assert_create_decision(
            decision,
            payload=expected_payload,
            operation_id=None,
            manager=mock_template_manager,
        )


# =============================================================================
# Template Execution Error Paths Tests (Enhanced Coverage)
# =============================================================================

class TestTemplateExecutionErrorPaths:
    """Tests for template execution error paths and edge cases."""

    def test_execute_template_not_found_enhanced(self, client, mock_template_manager, sample_template_id):
        """Test executing non-existent template returns 404."""
        mock_template_manager.create_workflow_from_template.side_effect = ValueError("Template not found")

        response = client.post(f"/api/workflow-templates/{sample_template_id}/execute")

        assert response.status_code == 404

    def test_execute_template_invalid_parameters(self, client, mock_template_manager, sample_template_id):
        """Test executing template with invalid parameters."""
        # A valid native workflow reaches dispatch; the orchestrator then fails.
        _install_native_execution_template(
            mock_template_manager, sample_template_id,
            workflow_id="wf_invalid")

        mock_orchestrator = MagicMock()
        mock_orchestrator.execute_workflow = AsyncMock(
            side_effect=Exception("Invalid parameters"))

        with patch(
            'advanced_workflow_orchestrator.get_orchestrator',
            return_value=mock_orchestrator,
        ), patch(
            'api.workflow_template_routes.require_workflow_executor_definition',
            new=AsyncMock(return_value=None),
        ):
            response = client.post(
                f"/api/workflow-templates/{sample_template_id}/execute",
                json={"invalid": "params"},
            )

        assert response.status_code == 500
        mock_orchestrator.register_workflow.assert_called_once()
        mock_orchestrator.execute_workflow.assert_awaited_once()
        args, kwargs = mock_orchestrator.execute_workflow.await_args
        assert args == ("wf_invalid",)
        assert kwargs["input_data"] == {"invalid": "params"}
        create_kwargs = mock_template_manager.create_workflow_from_template.call_args.kwargs
        assert create_kwargs["template_parameters"] == {"invalid": "params"}

    def test_execute_template_instantiation_failure(self, client, mock_template_manager, sample_template_id):
        """Test workflow instantiation failure handled gracefully."""
        mock_template_manager.create_workflow_from_template.side_effect = Exception("Instantiation failed")

        response = client.post(f"/api/workflow-templates/{sample_template_id}/execute")

        assert response.status_code == 500

    def test_execute_template_orchestrator_error(self, client, mock_template_manager, sample_template_id):
        """Test orchestrator exception during execute_template."""
        _install_native_execution_template(
            mock_template_manager, sample_template_id)

        mock_orchestrator = MagicMock()
        mock_orchestrator.execute_workflow = AsyncMock(
            side_effect=Exception("Orchestrator error"))

        with patch(
            'advanced_workflow_orchestrator.get_orchestrator',
            return_value=mock_orchestrator,
        ), patch(
            'api.workflow_template_routes.require_workflow_executor_definition',
            new=AsyncMock(return_value=None),
        ):
            response = client.post(
                f"/api/workflow-templates/{sample_template_id}/execute")

        assert response.status_code == 500
        mock_orchestrator.register_workflow.assert_called_once()
        mock_orchestrator.execute_workflow.assert_awaited_once()
        args, kwargs = mock_orchestrator.execute_workflow.await_args
        assert args == ("wf_123",)
        assert kwargs["input_data"] == {}
        create_kwargs = mock_template_manager.create_workflow_from_template.call_args.kwargs
        assert create_kwargs["template_parameters"] == {}


# =============================================================================
# Template Import Tests (Enhanced Coverage)
# =============================================================================

class TestTemplateImport:
    """Tests for template import endpoint."""

    def test_import_template_success(self, client, mock_template_manager, sample_template_id):
        """Test importing template as new workflow succeeds."""
        mock_template = MagicMock()
        mock_template.name = "Importable Template"
        mock_template_manager.get_template.return_value = mock_template

        result = {
            "status": "applied",
            "data": {
                "workflow_id": "wf_imported",
                "workflow_name": "Imported Importable Template",
                "editor_url": "/workflows/editor/wf_imported",
                "verification": {"status": "verified", "effect": "committed"},
            },
            "operation_id": "workflow-template:import:import-success",
            "audit_id": "audit-import-success",
        }

        with patch(
            "api.workflow_template_routes._import_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.post(
                f"/api/workflow-templates/{sample_template_id}/import"
                "?operation_id=import-success"
            )

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "message": "Template imported as 'Imported Importable Template'",
            "workflow_id": "wf_imported",
            "editor_url": "/workflows/editor/wf_imported",
            "verification": {"status": "verified", "effect": "committed"},
            "operation_id": "workflow-template:import:import-success",
            "audit_id": "audit-import-success",
        }

        decision.assert_called_once()
        args, kwargs = decision.call_args
        assert len(args) == 1
        assert args[0] is not None
        actor = kwargs.pop("actor")
        assert actor.id == "test-user"
        assert actor.role == UserRole.ADMIN
        assert kwargs == {
            "template_id": sample_template_id,
            "workflow_name": "Imported Importable Template",
            "template_parameters": {},
            "author_email": actor.email,
            "operation_id": "import-success",
            "manager": mock_template_manager,
        }
        mock_template_manager.create_workflow_from_template.assert_not_called()

    def test_import_template_member_forbidden(self, client_for_role, mock_template_manager, sample_template_id):
        """Import authorization is unchanged: members still receive HTTP 403."""
        with patch(
            "api.workflow_template_routes._import_workflow_template_decision"
        ) as decision:
            response = client_for_role(UserRole.MEMBER).post(
                f"/api/workflow-templates/{sample_template_id}/import"
            )

        assert response.status_code == 403
        decision.assert_not_called()
        mock_template_manager.create_workflow_from_template.assert_not_called()

    def test_import_template_not_found(self, client, mock_template_manager, sample_template_id):
        """Test importing non-existent template returns 404."""
        mock_template_manager.get_template.return_value = None

        with patch(
            "api.workflow_template_routes._import_workflow_template_decision"
        ) as decision:
            response = client.post(
                f"/api/workflow-templates/{sample_template_id}/import"
            )

        assert response.status_code == 404
        decision.assert_not_called()

    def test_import_template_customizations(self, client, mock_template_manager, sample_template_id):
        """Test importing template with customizations parameter."""
        mock_template = MagicMock()
        mock_template.name = "Customizable Template"
        mock_template_manager.get_template.return_value = mock_template

        body = {"customizations": {"timeout": 300}}
        result = {
            "status": "applied",
            "data": {
                "workflow_id": "wf_customized",
                "workflow_name": "Imported Customizable Template",
                "verification": {"status": "verified", "effect": "committed"},
            },
            "operation_id": "workflow-template:import:import-customized",
            "audit_id": "audit-import-customized",
        }

        with patch(
            "api.workflow_template_routes._import_workflow_template_decision",
            return_value=result,
        ) as decision:
            response = client.post(
                f"/api/workflow-templates/{sample_template_id}/import"
                "?operation_id=import-customized",
                json=body,
            )

        assert response.status_code == 200
        assert response.json() == {
            "status": "success",
            "message": "Template imported as 'Imported Customizable Template'",
            "workflow_id": "wf_customized",
            "editor_url": "/workflows/editor/wf_customized",
            "verification": {"status": "verified", "effect": "committed"},
            "operation_id": "workflow-template:import:import-customized",
            "audit_id": "audit-import-customized",
        }

        decision.assert_called_once()
        args, kwargs = decision.call_args
        assert len(args) == 1
        assert args[0] is not None
        actor = kwargs.pop("actor")
        assert actor.id == "test-user"
        assert actor.role == UserRole.ADMIN
        assert kwargs == {
            "template_id": sample_template_id,
            "workflow_name": "Imported Customizable Template",
            "template_parameters": body,
            "author_email": actor.email,
            "operation_id": "import-customized",
            "manager": mock_template_manager,
        }
        mock_template_manager.create_workflow_from_template.assert_not_called()

    def test_import_template_service_error(self, client, mock_template_manager, sample_template_id):
        """Test import with service error returns 500."""
        mock_template = MagicMock()
        mock_template.name = "Error Template"
        mock_template_manager.get_template.return_value = mock_template

        body = {"customizations": {"timeout": 300}}
        with patch(
            "api.workflow_template_routes._import_workflow_template_decision",
            side_effect=Exception("Import failed"),
        ) as decision:
            response = client.post(
                f"/api/workflow-templates/{sample_template_id}/import"
                "?operation_id=import-error",
                json=body,
            )

        assert response.status_code == 500

        decision.assert_called_once()
        args, kwargs = decision.call_args
        assert len(args) == 1
        assert args[0] is not None
        actor = kwargs.pop("actor")
        assert actor.id == "test-user"
        assert actor.role == UserRole.ADMIN
        assert kwargs == {
            "template_id": sample_template_id,
            "workflow_name": "Imported Error Template",
            "template_parameters": body,
            "author_email": actor.email,
            "operation_id": "import-error",
            "manager": mock_template_manager,
        }


# =============================================================================
# Template Search Error Paths Tests (Enhanced Coverage)
# =============================================================================

class TestTemplateSearchErrorPaths:
    """Tests for template search error paths and edge cases."""

    def test_search_empty_query(self, client, mock_template_manager):
        """Test search with empty query returns all templates."""
        mock_templates = [MagicMock(template_id="tpl_1", name="Template 1")]
        mock_templates[0].category = MagicMock()
        mock_templates[0].category.value = "automation"
        mock_templates[0].tags = []
        mock_template_manager.search_templates.return_value = mock_templates

        response = client.get("/api/workflow-templates/search?query=")

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)

    def test_search_no_results_enhanced(self, client, mock_template_manager):
        """Test search with non-matching query returns empty list."""
        mock_template_manager.search_templates.return_value = []

        response = client.get("/api/workflow-templates/search?query=nonexistent_xyz_123")

        assert response.status_code == 200
        data = response.json()
        assert data == []

    def test_search_service_error(self, client, mock_template_manager):
        """Test search service exception handled gracefully."""
        mock_template_manager.search_templates.side_effect = Exception("Search service error")

        response = client.get("/api/workflow-templates/search?query=test")

        # FastAPI global error handler catches exception
        assert response.status_code == 500

    def test_search_with_category_filter(self, client, mock_template_manager):
        """Test search behavior when combined with category."""
        mock_template_manager.search_templates.return_value = []

        response = client.get("/api/workflow-templates/search?query=automation&category=data_processing")

        # Note: Search endpoint doesn't have category parameter (list endpoint does)
        # This validates that query parameter is processed
        assert response.status_code == 200

