from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from core.workflow_template_system import WorkflowTemplateManager


@pytest.fixture
def source(tmp_path):
    directory = str(tmp_path / "templates")
    manager = WorkflowTemplateManager(directory)
    template = manager.create_template({
        "name": "Synthetic input",
        "description": "Test record",
        "category": "automation",
        "complexity": "beginner",
    })
    return directory, template.template_id


def test_two_preloaded_managers_record_both_uses(source):
    directory, template_id = source
    ready = Barrier(2, timeout=10)

    def increment():
        manager = WorkflowTemplateManager(directory)
        pending = manager.get_template(template_id)
        assert pending.usage_count == 0
        ready.wait()
        manager.record_template_usage(pending)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(increment) for _ in range(2)]
        for future in futures:
            future.result(timeout=15)

    assert WorkflowTemplateManager(directory).get_template(template_id).usage_count == 2


def test_stale_usage_keeps_peer_correction(source):
    directory, template_id = source
    stale = WorkflowTemplateManager(directory)
    peer = WorkflowTemplateManager(directory)
    peer.update_template(template_id, {"name": "Corrected name", "description": "Corrected text"})
    stale.record_template_usage(stale.get_template(template_id))
    readback = WorkflowTemplateManager(directory).get_template(template_id)
    assert readback.name == "Corrected name"
    assert readback.description == "Corrected text"
    assert readback.usage_count == 1


def test_stale_usage_does_not_recreate_deleted_template(source):
    directory, template_id = source
    stale = WorkflowTemplateManager(directory)
    peer = WorkflowTemplateManager(directory)
    assert peer.delete_template(template_id)
    stale.record_template_usage(stale.get_template(template_id))
    assert WorkflowTemplateManager(directory).get_template(template_id) is None


def test_first_built_in_usage_persists_across_managers(tmp_path):
    directory = str(tmp_path)
    manager = WorkflowTemplateManager(directory)
    builtin = next(iter(manager.templates.values()))
    assert builtin.template_id not in manager.template_files
    manager.record_template_usage(builtin)
    assert builtin.usage_count == 1
    reloaded = WorkflowTemplateManager(directory).get_template(builtin.template_id)
    assert reloaded.usage_count == 1
