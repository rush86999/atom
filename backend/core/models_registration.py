
"""
Central registration point for all SQLAlchemy models to prevent circular dependencies.

IMPORTANT: Optional model modules (accounting, service_delivery, saas, ecommerce)
are conditionally imported to prevent recursion during test setup. They are only
imported when NOT in a testing environment to avoid heavy initialization.
"""
import os
import sys

# 1. Base should be imported first
from core.database import Base

# 2. Import all models to ensure they are registered with the Base
import core.models
import core.auto_dev.models
# User preference store (defines the user_preferences table and its service).
# Required in every environment, including fresh hosted schemas and tests, so
# it must stay outside the optional/testing-gated imports below.
import core.user_preference_service  # noqa: F401
# Durable Canvas grading run store (the startup worker imports this module).
# Imported here so the shared Base.metadata sees canvas_grade_runs before the
# application's startup create_all / metadata consumers run.
import core.canvas_grade_runs  # noqa: F401
# Durable workspace Automation Tables models (tables, columns, rows, receipts,
# trigger intents/bindings, workflow effects) must share the same Base in every
# environment, including fresh PostgreSQL initialization and tests.
import core.workspace_table_models  # noqa: F401

# 3. Optional model modules - only import in production (NOT during tests)
# This prevents recursion during test initialization
# Check multiple indicators for test environment
def _is_testing():
    """Check if we're in a testing environment."""
    return (
        os.environ.get("PYTEST_CURRENT_TEST") is not None or
        os.environ.get("TESTING") is not None or
        "pytest" in sys.argv or
        "unittest" in sys.argv or
        sys.modules.get("pytest") is not None
    )

TESTING = _is_testing()

if not TESTING:
    try:
        import accounting.models
        import service_delivery.models
        import saas.models
        # import ecommerce.models  # Disabled: Models consolidated to core.models
        # apps.ai_employee removed — the core AI agent system provides the same
        # value. The module had a hardcoded Windows debug path, was never
        # mounted in main_api_app, and duplicated agent-execution functionality.
    except ImportError:
        # Optional modules may not exist in all environments
        pass

# 4. Export Base for convenience
__all__ = ["Base"]
