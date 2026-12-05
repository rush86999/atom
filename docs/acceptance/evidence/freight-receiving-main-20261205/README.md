# Freight and receiving integration on current main

Composed #1196 `0fc8ec1ab` and #1206 `7445f31ec` on main `19b88c7d`. The clean tree was `eaa2809125a907e6afa99c8fa85d09218a202a25`.

On Python 3.11, 11 focused route/source/work-request tests passed with the selection `freight or receiving or route_marker or stale`. All 5 cases in `test_task_wait_process_recovery.py` passed. These use real subprocess restarts and controlled sources, with checks for no model polling while prerequisites are missing, recovery without replay, a successor crash and lease recovery, repeated waits, and overlapping source delivery that advances once.

This does not establish real third-party transport or two elapsed days. The elapsed trials continue separately on their frozen inputs.
