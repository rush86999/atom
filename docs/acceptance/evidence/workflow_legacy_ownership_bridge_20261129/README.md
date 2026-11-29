# Sealed legacy ownership and cutover bridge — partial qualification

Executed checkpoint: `fe64fa3b1`, on `codex/workflow-native-ownership-20261129`. PR1082 remains draft; the successor has not been merged into main or submitted as whole-family acceptance.

An explicit managed-owner action verifies the exact legacy subscription creator/application against the current scoped grant and server-issued OAuth application provenance. It commits a separate authenticated private proof and receipt, with zero native mutation. The later explicit from-now consent derives the canonical plan binding from that proof. The original unbound enrollment operation is unchanged.

Deletion, creation and creation-only replan use that separately proved binding. Native ownership is checked again before deletion, and the issuer operation/audit are reclaimed inside the existing dispatch transaction. Missing proof/issuer evidence, changed native creator/application and issuer loss after the final native read refuse dispatch. The controlled full positive verifies one deletion, one canonical creation and SQL/native-read-only replay.

Local Python 3.11 results:

- Ownership plus existing preparation/deletion/creation/replan/full-upgrade consumers: **70 passed**, 119.99s.
- Fresh-process sealed proof, with native transport explicitly forbidden, plus CI registration/preservation: **68 passed, 625 deselected**, 28.13s. The deselected generated shell matrix still requires hosted qualification.

`verification.json` names scopes, retained failing checkpoints and the corrected test-draft expectation. Its ten source files were compared byte-for-byte with Git objects at the checkpoint. Raw logs remain private; no historical negative log was regenerated.

Outstanding: public status and Full/Core verification action, actual editor acceptance after that surface changes, wider downstream/restart/transport qualification, Python 3.14 and exact-head hosted checks. This packet does not certify live OAuth/provider behavior, deployment, the complete source family or the whole app.
