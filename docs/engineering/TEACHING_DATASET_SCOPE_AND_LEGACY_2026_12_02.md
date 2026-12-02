# Dataset teaching scope and original promotion journals

A reviewed lesson could remain in work-time recall after its dataset moved out
of the reviewed workspace or tenant scope while retaining the same id/hash.
The existing source collector correctly excluded the dataset; the lesson reader
only compared id, version and status. Both owner and sibling recall were affected.

The successor reuses the source collector's exact scope predicate and groups
lookups by frozen reviewed scope. Original promotion journals did not copy scope
fields. Those remain usable only when the existing saved promotion matches the
candidate, thread, agent, digest, revision and promoted entry. Neither the current
reader nor the dataset's new scope can supply historical authority. No journal,
dataset, schema, permissions or sibling-sharing policy is rewritten.

## Recorded evidence

- Original hosted scope probe:4failed/2passed; unchanged sources passed.
- First focused successor:35passed. Expanded successor:57passed, zero skipped.
- Selected affected comparison, Python3.11:345cases each on frozen family
  baseline45f0a5318d15 and candidate03ada33ab08f;338passed/7failed each, identical
  full selected case and failure IDs. This is not a whole-main baseline.
- The source-validator tests preserve pending and already-flushed caller edits
  without committing them. This does not certify the caller behavior of every
  surrounding lesson reader.
- Metadata-only main CI registration: original1failed/2passed for a missed order
  entry retained, then3passed after correction. All accepted jobs/settings/steps
  and the original freshness command remain;27new controls are additive.
- Two Python3.14 attempts stopped before tests: first missing lxml native headers,
  then native compilation failure after supplying them. Each ran zero tests.
  Production dependency pins and supported-install claims remain unchanged.

[The evidence packet](../acceptance/evidence/teaching_dataset_scope_df21e0dfd/README.md)
keeps original logs/XML, source and artifact Git locators, public-derivative
provenance and a no-application-import postflight checker. Disposable runner
SQLite files were not uploaded; there is no retained remote DB snapshot claim.
The original submitted1116 and diagnostic branches are preserved.

This is source-freshness and backward-compatibility evidence from a mounted public
API fixture with synthetic principal override and real SQLite readers. It does
not establish canonical auth/browser, unfamiliar-model learning transfer,
PostgreSQL/multiworker, employee task completion or whole-app graduation quality.
The143claim identities,18goals and incomplete whole-app status are unchanged.
Current-main/evidence review, fresh17delivery checks and post-merge readback still
apply before merge acceptance.
