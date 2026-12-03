"""Actual served employee source-access wait, response loss and later UI answer.

Synthetic authentication and controlled authorized catalog only. No model/provider,
real external waiting duration or final business-result quality qualification.
"""
import os
import pytest
from tests.test_assignment_routes import route_env
from tests.test_assignment_launch_browser_recovery import _actual_panel_recovers_original


@pytest.mark.skipif(os.getenv("ATOM_ASSIGNMENT_LAUNCH_BROWSER") != "1", reason="explicit hosted browser world required")
def test_actual_initial_information_wait_source_answer_and_reload(route_env, tmp_path, monkeypatch):
    _actual_panel_recovers_original(route_env, tmp_path, monkeypatch,
                                   employee=True, initial_information=True)
