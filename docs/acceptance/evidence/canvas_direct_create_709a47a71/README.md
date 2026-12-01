# Direct context creation receipts

Final runtime709a47a71. Python3.14:30pass46.90s, seven source hashes unchanged before/after. Python3.11:29pass58.40s before final object-read normalization; then the added normalization/recovery edge passes17.57s. This packet does not mislabel the two3.11 runs as one final-source30-control gate. Full combined reproduction remains required.

Direct create uses a distinct sealed action. Same original creates once; different operation against an existing context refuses rather than merging. Preparation commit=False remains caller-owned without an audit/commit. The real-SQL readback edge commits context+audit, induces only the caller object read failure, reports503COMMITTED_UNVERIFIED and recovers the original through public GET. Binding/current authority twins remain in the final30. No actual model/provider/browser/live database/PG/multiworker or whole-family claim.

Run from backend with TESTING=1, unique scratch DATABASE_URL/basetemp and python3.14 -m pytest -p no:randomly -p no:rerunfailures -p tests.canvas_no_model_gate tests/test_canvas_context_lifecycle_receipt_contract.py tests/test_canvas_binding_receipt_contract.py tests/test_canvas_chat_binding_authority_contract.py -q. Never reuse retained roots.
