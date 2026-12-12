# Check a hosted model on two routing decisions

Use this check before relying on a particular model build to decide when
work can proceed. One synthetic quote lacks information and requires a
human decision. In the second case, research is complete and work can
advance. Both cases use the same Atom goal router and scoring rules as the
local model probe.

## Run the offline controls

From the repository root with backend dependencies installed, run

```sh
TESTING=1 PYTHONPATH=backend:scripts/acceptance python -m pytest -q --noconftest scripts/acceptance/test_hosted_goal_qualification.py
```

These tests simulate provider responses. A passing test suite confirms
the scorer behaves as expected. It gives no provider a passing grade.

## Interpret a controlled run

The hosted library requires an initialized service, a specific provider
and model, the expected build echoed by the provider, a fresh call log,
and a counter of actual inference requests. Use a dedicated test service
and a disposable database. Keep credentials and raw call logs private.
The counter measures requests after dispatch. A separate limit at the
transport must prevent retries and unexpected charges before dispatch.

- **Decision** records whether the parsed action matches the expected
  outcome without falling back. A valid response can still choose the
  wrong action.
- **Identity** requires the requested and served routes to match, plus
  a provider response identifying the expected build. An alias in a
  settings screen cannot establish which build answered.
- **Request count** requires one request per case and two in total.
  Investigate retries or other requests before repeating a failed run.

Only a passing overall status qualifies both decisions. Review each failed
case and its rejection reasons. If a provider omits the build, keep the
task under human review until you can verify a suitable route. Repeat
the check after a model change. These two decisions alone cannot qualify
a model for unrelated work, promote an agent or grant it authority to act.
