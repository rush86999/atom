import os
from pathlib import Path

import pytest

import core.workflow_catalog_path as catalog_module
from core.workflow_catalog_path import workflow_catalog_path

ENV_VAR = "ATOM_WORKFLOW_CATALOG_DIR"


def test_default_path_after_chdir(monkeypatch, tmp_path):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    expected = os.path.join(
        os.path.dirname(os.path.dirname(catalog_module.__file__)),
        "workflows.json",
    )
    assert workflow_catalog_path() == expected


def test_dockerfile_declares_catalog_dir_and_env_override(tmp_path, monkeypatch):
    dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile"
    assert "ENV ATOM_WORKFLOW_CATALOG_DIR=/app/backend/data" in dockerfile.read_text().splitlines()
    monkeypatch.setenv(ENV_VAR, str(tmp_path))
    assert workflow_catalog_path() == os.path.join(str(tmp_path), "workflows.json")


def test_configured_missing_catalog_file_is_not_created(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_VAR, str(tmp_path))
    catalog = tmp_path / "workflows.json"
    assert workflow_catalog_path() == str(catalog)
    assert not catalog.exists()


def test_configured_existing_catalog_file_is_unchanged(monkeypatch, tmp_path):
    catalog = tmp_path / "workflows.json"
    data = b"not json; must not be read or rewritten\n"
    catalog.write_bytes(data)
    monkeypatch.setenv(ENV_VAR, str(tmp_path))
    assert workflow_catalog_path() == str(catalog)
    assert catalog.read_bytes() == data


@pytest.mark.parametrize("value", ["", "   ", ".", "relative/catalog"])
def test_invalid_configured_directory_raises_value_error(monkeypatch, tmp_path, value):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(ENV_VAR, value)
    with pytest.raises(ValueError):
        workflow_catalog_path()


def test_missing_configured_directory_raises_file_not_found(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_VAR, str(tmp_path / "missing"))
    with pytest.raises(FileNotFoundError):
        workflow_catalog_path()


def test_configured_file_raises_not_a_directory_and_is_unchanged(monkeypatch, tmp_path):
    not_a_directory = tmp_path / "catalog"
    data = b"keep\n"
    not_a_directory.write_bytes(data)
    monkeypatch.setenv(ENV_VAR, str(not_a_directory))
    with pytest.raises(NotADirectoryError):
        workflow_catalog_path()
    assert not_a_directory.read_bytes() == data


def test_saved_record_is_visible_to_engine_and_mobile(monkeypatch, tmp_path):
    from api import mobile_workflows
    from core import workflow_endpoints
    from core.workflow_engine import WorkflowEngine

    monkeypatch.setenv(ENV_VAR, str(tmp_path))
    catalog = workflow_catalog_path()
    assert Path(catalog) == tmp_path / "workflows.json"
    monkeypatch.setattr(workflow_endpoints, "WORKFLOWS_FILE", catalog)

    record = {"id": "x", "name": "Persisted workflow", "steps": []}
    workflow_endpoints.save_workflows([record])
    assert workflow_endpoints.load_workflows() == [record]
    assert WorkflowEngine._load_workflow_by_id(None, "x") == record
    assert mobile_workflows._load_workflow_definition(None, "x") == record


@pytest.mark.asyncio
async def test_mobile_workflows_stats_and_versioning_catalog_lookup(monkeypatch, tmp_path):
    import json
    from datetime import datetime
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from api import mobile_workflows, workflow_versioning_endpoints

    monkeypatch.setenv(ENV_VAR, str(tmp_path))
    distinctive_steps = [
        {"id": "step-distinctive-41", "name": "Validate freight manifest", "type": "task"},
        {"id": "step-distinctive-42", "name": "Dispatch custom carrier", "type": "task"},
    ]
    record = {
        "id": "x",
        "name": "Distinctive catalog workflow",
        "steps": distinctive_steps,
    }
    (tmp_path / "workflows.json").write_text(
        json.dumps([record]), encoding="utf-8"
    )

    created_at = datetime(2026, 1, 2, 3, 4, 5)
    executions = [
        SimpleNamespace(created_at=created_at, status=status)
        for status in ("completed", "COMPLETED", "FAILED", None)
    ]
    fake_db = MagicMock()
    fake_db.query.return_value.filter.return_value.all.return_value = executions

    result = await mobile_workflows.get_mobile_workflows(
        limit=10, offset=0, db=fake_db
    )
    assert len(result) == 1
    assert result[0].id == "x"
    assert result[0].execution_count == 4
    assert result[0].success_rate == 50.0

    workflow_data = await workflow_versioning_endpoints.get_workflow_data("x")
    assert workflow_data["steps"] == distinctive_steps
