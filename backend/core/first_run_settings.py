"""First-run runtime settings bootstrap for fresh local SQLite installs.

Early model-policy reads expect the existing ``runtime_settings`` table. On a
brand-new local SQLite database the schema has not been created yet, so those
reads log missing-table errors. Create only that existing table when the
database is empty and the runtime is a local development environment. Existing
schemas, tests and production are never modified; database errors propagate.
"""

from __future__ import annotations

import os
from typing import Mapping

from sqlalchemy import inspect

from core.models import RuntimeSetting


_TEST_FLAGS = ("TESTING", "PYTEST_CURRENT_TEST", "PYTEST_VERSION")
_LOCAL_ENVIRONMENTS = {"", "development", "local"}


def _is_local_first_run(env: Mapping[str, str]) -> bool:
    if any(env.get(flag) is not None for flag in _TEST_FLAGS):
        return False

    environment = (env.get("ENVIRONMENT") or "").strip().lower()
    return environment in _LOCAL_ENVIRONMENTS


def ensure_first_run_settings(engine, env: Mapping[str, str] | None = None) -> bool:
    """Create ``runtime_settings`` only on an empty fresh local SQLite DB.

    Returns True when the table was created, otherwise False. Errors raised by
    the database are intentionally not caught.
    """
    if env is None:
        env = os.environ

    if not _is_local_first_run(env):
        return False

    if engine.dialect.name != "sqlite":
        return False

    inspector = inspect(engine)
    if inspector.get_table_names() or inspector.get_view_names():
        return False

    RuntimeSetting.__table__.create(bind=engine, checkfirst=True)
    return True
