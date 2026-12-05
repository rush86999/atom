# Assignment episode, artifact and draft composition

PR heads #1210 `e4765ea30`, #1212 `36d655837`, and #1219 `9c5c4da16` compose without conflicts. Local composed tree `d056a22b0ae2941aa419a85749f6fcbe2b83962b`.

Python 3.11 ran `tests/test_assignment_launch_receipt_contract.py`, `tests/test_office_path_launch_anchor.py`, and `tests/integration/test_a11y_api_response_headers.py` with `TESTING=1 PYTHONPATH=. python3.11 -m pytest -p no:rerunfailures -q`. Result: 71 passed and 3 failed. The browser-readable download filename header control passed.

Main `c5c59390d` independently reproduced all three failures using the same interpreter and settings:

- `test_api_returns_content_type_header`
- `test_api_supports_head_requests_for_resources`
- `test_api_responses_include_api_version`

This composition check does not replace hosted PR checks or the individual browser and multi-process probes.

The same composed tree also passed 32 controlled source-continuation tests in `test_task_wait_source_trigger_contract.py`, `test_external_fact_recovery_identity.py`, and `test_assignment_external_reply_identity.py` on Python 3.11. These checks cover changed material under a repeated reply identity, replay, cancellation and workspace refusal, and rechecking exact identity after a competing write. The inputs come from controlled sources. Live third-party transport and genuine elapsed-time completion remain separate acceptance requirements.
