import os
from typing import Optional

_ENV_VAR = "ATOM_WORKFLOW_CATALOG_DIR"


def workflow_catalog_data_dir() -> Optional[str]:
    """Return the validated configured app-data directory, if configured."""
    directory = os.environ.get(_ENV_VAR)
    if directory is None:
        return None
    if not directory.strip() or not os.path.isabs(directory):
        raise ValueError(f"{_ENV_VAR} must be a non-empty absolute directory path")
    if not os.path.exists(directory):
        raise FileNotFoundError(f"{_ENV_VAR} directory does not exist: {directory}")
    if not os.path.isdir(directory):
        raise NotADirectoryError(f"{_ENV_VAR} is not a directory: {directory}")
    return directory


def workflow_catalog_path() -> str:
    """Return the workflow catalog path, using an optional validated data directory."""
    directory = workflow_catalog_data_dir()
    if directory is None:
        return os.path.join(os.path.dirname(os.path.dirname(__file__)), "workflows.json")
    return os.path.join(directory, "workflows.json")


def workflow_template_storage_dir() -> Optional[str]:
    """Return the configured workflow-template directory, if configured."""
    directory = workflow_catalog_data_dir()
    if directory is None:
        return None
    return os.path.join(directory, "workflow_templates")
