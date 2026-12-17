import os

_ENV_VAR = "ATOM_WORKFLOW_CATALOG_DIR"


def workflow_catalog_path() -> str:
    """Return the workflow catalog path, using an optional validated data directory."""
    directory = os.environ.get(_ENV_VAR)
    if directory is None:
        return os.path.join(os.path.dirname(os.path.dirname(__file__)), "workflows.json")
    if not directory.strip() or not os.path.isabs(directory):
        raise ValueError(f"{_ENV_VAR} must be a non-empty absolute directory path")
    if not os.path.exists(directory):
        raise FileNotFoundError(f"{_ENV_VAR} directory does not exist: {directory}")
    if not os.path.isdir(directory):
        raise NotADirectoryError(f"{_ENV_VAR} is not a directory: {directory}")
    return os.path.join(directory, "workflows.json")
