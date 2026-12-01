"""Existing controlled process worker with external transport explicitly denied."""
from pathlib import Path
import runpy
import sys

backend = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(backend))
import tests.controlled_network_guard  # noqa: E402,F401

runpy.run_path(str(Path(__file__).with_name(
    "generic_information_wait_process_worker.py")), run_name="__main__")
