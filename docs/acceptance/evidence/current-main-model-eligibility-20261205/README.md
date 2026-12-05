# Model eligibility and route identity on current main

The tested tree `e601cd2fa7c3be430de8bd1c9ac3b28506b68ab7` matches main commit `a98ed64f`. Python 3.11 ran `tests/test_model_route_identity.py` and `tests/test_graduation_route_runtime.py`: 127 passed, 6 warnings.

Controls include keeping capable lower-cost routes eligible, refusing cheaper routes below the evidence floor, rejecting out-of-scope providers, and requiring a fresh valid route for effects after restart. This is a controlled regression suite. Actual served-model quality and comparative cost across providers, including Flash, remain open for Goal 2.
