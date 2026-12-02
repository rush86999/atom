# Current-tier graduation audit readback

Source `6ef982574a5d`. Public audit route plus scratch SQLite reproduces a cached-enum mismatch: three failures/five passes before,22/22 passes on each Python3.11/3.14 afterward;692 CI-preservation checks pass. A normal stored-string baseline already passes. The repair uses the same maturity value for response and recent lookup. Scope, counts, order, ten-item cap and missing/foreign refusals are preserved; no promotion or write is introduced.

Raw logs/XML are exact copies. Original setup failures and the two-failure CI registration attempt stay retained and classified in PROVENANCE.json; they are not product baseline failures. Principal dependency and optional memory initialization are doubled, so no canonical-auth, browser, real-model, full-graduation or whole-app proof is claimed. See the source work order and comprehensive graduation guide. Run `python3 postflight_checks.py` here for read-only evidence joins. No live world or API calls are needed.

Exact-byte evidence exceptions: `baseline/pytest.log`, `baseline/junit.xml` and `ci-registration-negative.xml` retain pytest’s original trailing whitespace. These three files must not be trimmed; they are byte-verified against retained originals. Other changed files pass the ordinary whitespace check.
