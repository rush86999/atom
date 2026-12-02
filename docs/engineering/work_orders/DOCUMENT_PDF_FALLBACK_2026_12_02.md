# Real PDF fallback at the public document boundary

Status: tests proposed, hosted result pending. Source baseline main2d16f56c166b. This is a bounded part of the existing authorized-data/document goals, not a new completion denominator.

The Documents input advertises PDF. Existing extraction-honesty route controls use real DOCX and workbook bytes; the inspected PDF parser controls double the parser. This probe adds real reportlab-generated PDF bytes through the same existing public upload/read/export fixture, real pypdf fallback, scratch SQL and real LanceDB. Only the existing embedding leaf and authentication fixture are controlled. Optional Docling is deliberately unavailable. Existing complete-file primary CI selection already includes this file; no selection/skip/timeout is weakened.

Required cases: a two-page text PDF preserves both texts and order through upload/read/version-matched JSON export; malformed, blank and whitespace-only PDF refuse with typed422 before files/index/SQL/background effects; missing pypdf refuses instead of inventing source text. Earlier DOCX/workbook and literal-placeholder positive/refusal twins remain intact.

No local app import/test/database/server/browser/model/install/build. The diagnostic runs on a disposable hosted runner with isolated paths and offline model toggles; it retains source identity, JUnit and test output only. No new dependency or runtime implementation is added. Passing would qualify only controlled backend fallback extraction/retention/refusal, not browser preview, OCR/images, arbitrary PDF layout/table quality, provider extraction, model grounding, restart durability, PostgreSQL/multiworker or whole-app completion. Preserve143 claims/18 goals and app_complete:false.
