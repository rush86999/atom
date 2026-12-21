"""
Unit Tests for Formula Memory System
Tests formula storage, search, lineage, and execution.
"""

import json
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch
import pytest


@contextmanager
def _db_session_context(session):
    """Adapt a mock session to the get_db_session() context manager."""
    yield session


def _formula_row(name="Net Profit", expression="Revenue - Cost"):
    """Build an isolated SQL formula row without touching a real database."""
    row = MagicMock()
    row.id = "formula_1"
    row.name = name
    row.expression = expression
    row.domain = "finance"
    row.parameters = json.dumps([
        {"name": "Revenue", "type": "number"},
        {"name": "Cost", "type": "number"},
    ])
    row.description = "Calculate the net profit from revenue and cost"
    row.dependencies = "[]"
    row.creator_id = "user1"
    row.tenant_id = None
    return row


def _gateway_instance():
    """Load the gateway class that implements the current formula handlers."""
    import importlib
    import pkgutil

    candidate_modules = (
        "core.agent_gateway",
        "core.gateway",
        "core.atom_gateway",
        "core.unified_gateway",
        "core.formula_gateway",
        "api.agent_gateway",
        "api.gateway",
        "api.gateway_routes",
        "api.formula_gateway",
    )

    def _find_gateway(module):
        for candidate in vars(module).values():
            if (
                isinstance(candidate, type)
                and callable(getattr(candidate, "_handle_fetch_formulas", None))
                and callable(getattr(candidate, "_handle_apply_formula", None))
            ):
                return candidate
        return None

    seen = set()
    for module_name in candidate_modules:
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        seen.add(module_name)
        gateway_cls = _find_gateway(module)
        if gateway_cls is not None:
            return object.__new__(gateway_cls)

    for package_name in ("core", "api"):
        try:
            package = importlib.import_module(package_name)
        except Exception:
            continue
        package_path = getattr(package, "__path__", None)
        if not package_path:
            continue
        for module_info in pkgutil.iter_modules(package_path):
            if "gateway" not in module_info.name.lower():
                continue
            module_name = f"{package_name}.{module_info.name}"
            if module_name in seen:
                continue
            try:
                module = importlib.import_module(module_name)
            except Exception:
                continue
            gateway_cls = _find_gateway(module)
            if gateway_cls is not None:
                return object.__new__(gateway_cls)

    raise ImportError("Could not locate gateway with formula handlers")


@pytest.fixture
def mock_lancedb():
    """Mock LanceDB handler."""
    lancedb = MagicMock()
    lancedb.get_table.return_value = MagicMock()
    lancedb.add_document.return_value = True
    lancedb.search.return_value = []
    return lancedb


@pytest.fixture
def mock_get_lancedb_handler(mock_lancedb):
    """Patch the lazy LanceDB lookup where FormulaMemoryManager imports it."""
    with patch(
        "core.lancedb_handler.get_lancedb_handler",
        return_value=mock_lancedb,
    ) as handler:
        yield handler


@pytest.fixture
def formula_manager(mock_get_lancedb_handler):
    """Create a FormulaMemoryManager whose lazy LanceDB lookup is isolated."""
    from core.formula_memory import FormulaMemoryManager

    return FormulaMemoryManager("test_workspace")


@pytest.fixture
def mock_db_session():
    """Mock database session."""
    session = MagicMock()
    session.query.return_value.filter.return_value.all.return_value = []
    session.query.return_value.filter.return_value.first.return_value = None
    return session


class TestFormulaMemoryManager:
    """Tests for FormulaMemoryManager class."""

    def test_add_formula_basic(
        self,
        formula_manager,
        mock_lancedb,
        mock_get_lancedb_handler,
        mock_db_session,
    ):
        """Test adding a basic formula."""
        with patch(
            "core.database.get_db_session",
            return_value=_db_session_context(mock_db_session),
        ):
            formula_id = formula_manager.add_formula(
                expression="Revenue - Cost",
                name="Net Profit",
                domain="finance",
                use_case="Calculate the net profit from revenue and cost"
            )

        # Should return a formula ID
        assert formula_id is not None
        mock_get_lancedb_handler.assert_called_once_with("test_workspace")
        mock_lancedb.add_document.assert_called_once()

    def test_search_formulas(
        self,
        formula_manager,
        mock_lancedb,
        mock_db_session,
    ):
        """Test searching for formulas."""
        mock_lancedb.search.return_value = [
            {
                "id": "formula_1",
                "text": "Net Profit. Calculate profit. Domain: finance",
                "metadata": json.dumps({
                    "formula_id": "formula_1",
                    "expression": "Revenue - Cost",
                    "name": "Net Profit",
                    "domain": "finance",
                    "parameters": "[]"
                }),
                "_distance": 0.15
            }
        ]
        mock_db_session.query.return_value.filter.return_value.all.return_value = [
            _formula_row()
        ]

        with patch(
            "core.database.get_db_session",
            return_value=_db_session_context(mock_db_session),
        ):
            results = formula_manager.search_formulas(
                "calculate profit",
                include_definition=True,
            )

        assert len(results) == 1
        assert results[0]["name"] == "Net Profit"
        assert results[0]["expression"] == "Revenue - Cost"

    def test_apply_formula_success(self, formula_manager, mock_db_session):
        """Test executing a formula with valid inputs."""
        mock_db_session.query.return_value.filter.return_value.first.return_value = (
            _formula_row()
        )

        with patch(
            "core.database.get_db_session",
            return_value=_db_session_context(mock_db_session),
        ):
            result = formula_manager.apply_formula(
                formula_id="formula_1",
                inputs={"Revenue": 1000, "Cost": 400}
            )

        assert result["success"] is True
        assert result["result"] == 600

    def test_apply_formula_missing_param(self, formula_manager, mock_db_session):
        """Test formula execution with missing parameter."""
        mock_db_session.query.return_value.filter.return_value.first.return_value = (
            _formula_row()
        )

        with patch(
            "core.database.get_db_session",
            return_value=_db_session_context(mock_db_session),
        ):
            result = formula_manager.apply_formula(
                formula_id="formula_1",
                inputs={"Revenue": 1000}  # Missing Cost
            )

        assert result["success"] is False
        assert result.get("result") is None
        assert "Cost" in result["error"]


class TestFormulaExtractor:
    """Tests for FormulaExtractor class."""

    def test_detect_domain(self):
        """Test domain detection from column names."""
        from core.formula_extractor import FormulaExtractor
        
        extractor = FormulaExtractor()
        
        assert extractor._detect_domain("Net Profit", ["Revenue", "Cost"]) == "finance"
        assert extractor._detect_domain("Sales Target", ["Quota"]) == "sales"
        assert extractor._detect_domain("Random Column", ["Other"]) == "general"

    def test_column_letter_to_number(self):
        """Test Excel column letter conversion."""
        from core.formula_extractor import FormulaExtractor
        
        extractor = FormulaExtractor()
        
        assert extractor._column_letter_to_number("A") == 1
        assert extractor._column_letter_to_number("B") == 2
        assert extractor._column_letter_to_number("Z") == 26
        assert extractor._column_letter_to_number("AA") == 27

    def test_detect_formula_type(self):
        """Test formula type detection."""
        from core.formula_extractor import FormulaExtractor
        
        extractor = FormulaExtractor()
        
        assert extractor._detect_formula_type("=SUM(A1:B2)") == "SUM"
        assert extractor._detect_formula_type("=AVERAGE(C1:C10)") == "AVERAGE"
        assert extractor._detect_formula_type("=A1-B1") == "ARITHMETIC"
        assert extractor._detect_formula_type("=CUSTOM(X)") == "CUSTOM"


class TestFormulaGateway:
    """Tests for current formula gateway handlers."""

    @pytest.mark.asyncio
    async def test_fetch_formulas(self):
        """Test formula fetch through the current gateway handler."""
        manager = MagicMock()
        manager.search_formulas.return_value = [
            {
                "id": "formula_1",
                "name": "Net Profit",
                "expression": "Revenue - Cost",
                "domain": "finance",
                "use_case": "Calculate net profit",
                "parameters": [{"name": "Revenue", "type": "number"}],
                "content": "rich card content",
            }
        ]

        with patch(
            "core.formula_memory.get_formula_manager",
            return_value=manager,
        ) as mock_get_manager:
            gateway = _gateway_instance()
            result = await gateway._handle_fetch_formulas({
                "query": "profit",
                "domain": "finance",
                "workspace_id": "default",
                "limit": 3,
            })

        mock_get_manager.assert_called_once_with("default")
        manager.search_formulas.assert_called_once_with(
            query="profit",
            domain="finance",
            limit=3,
            include_definition=True,
        )
        assert result["status"] == "success"
        assert result["count"] == 1
        assert result["formulas"][0]["id"] == "formula_1"
        assert result["formulas"][0]["name"] == "Net Profit"
        assert result["formulas"][0]["expression"] == "Revenue - Cost"
        assert result["formulas"][0]["domain"] == "finance"
        assert result["formulas"][0]["use_case"] == "Calculate net profit"

    @pytest.mark.asyncio
    async def test_apply_formula(self):
        """Test formula apply through the current gateway handler."""
        manager = MagicMock()
        manager.apply_formula.return_value = {
            "success": True,
            "result": 600,
            "formula_name": "Net Profit",
        }
        manager.get_formula.return_value = {
            "id": "formula_1",
            "name": "Net Profit",
            "expression": "Revenue - Cost",
            "domain": "finance",
        }

        with patch(
            "core.formula_memory.get_formula_manager",
            return_value=manager,
        ) as mock_get_manager:
            gateway = _gateway_instance()
            result = await gateway._handle_apply_formula({
                "formula_id": "formula_1",
                "inputs": {"Revenue": 1000, "Cost": 400},
                "workspace_id": "default",
            })

        mock_get_manager.assert_called_once_with("default")
        manager.apply_formula.assert_called_once_with(
            "formula_1",
            {"Revenue": 1000, "Cost": 400},
        )
        manager.get_formula.assert_called_once_with("formula_1")
        assert result["result"] == 600


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
