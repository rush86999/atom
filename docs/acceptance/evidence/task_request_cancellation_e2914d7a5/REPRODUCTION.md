# Reproduction and provenance

Checkout executed source `e2914d7a54ba`. Both backend runs used TESTING=1, PYTEST_DISABLE_PLUGIN_AUTOLOAD=1, PYTHONDONTWRITEBYTECODE=1, backend PYTHONPATH, fresh scratch DATABASE_URL/data/Lance/office directories and a synthetic signing key. No live dev database was opened.

For each interpreter3.11/3.14: `python -m pytest -c /dev/null --noconftest -p no:cacheprovider backend/tests/test_nav_stub_task_crud.py backend/tests/api/test_chat_task_durability.py backend/tests/test_web_projects_durable_boundary.py -q --tb=short --basetemp <new-scratch>/worlds --junitxml <new-scratch>/junit.xml`. These are the three affected files, not the unrelated CI-layout tests included in the prior167count.

Frontend used TZ=America/Toronto and the exact existing `Tasks and Projects authority and confirmation controls` step in `.github/workflows/ci.yml`, followed by local TypeScript `--noEmit`. Logs are original retained command outputs, not regenerated reports. Published scripts are the exact child bytes used by the successful browser run.

The supervisor verified owner world-storage configuration, mounted portable-volume identity, maintenance interlock and read-only shared registry lock before creating a new isolated world. It required >11GiB internal free and stopped only its own processes below10GiB. Backend outbound TCP was denied; browser network was restricted to its loopback frontend/backend. Auth used one canonical password/JWT submission with no dependency override. The actual backend restarted on the same database after loss; lifespan was off. No source/config/profile gate was changed by the test. Private configuration/credentials and raw logs remain private; no claim that these published scripts alone reproduce the entire local launch is made.

Run `python postflight_checks.py` inside this evidence directory to verify captured joins. Independently resolve each source blob against the executed source and artifact blob against the evidence commit in MANIFEST.json. Prefixes are12characters to avoid prior scanner false positives; do not infer integrity merely from a passing summary.
