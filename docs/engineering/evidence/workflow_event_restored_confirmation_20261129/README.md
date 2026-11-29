# Restored grant confirms only the original uncertain effect

Runtime `36467b3d7`. Failure-first same-account/foreign-account callback twins produced **1 failed, 1 passed**, 9 deselected, 6 warnings, 18.49 seconds. A restored credential could not confirm a previously dispatched uncertain creation even for the same native mailbox.

Dispatch remains bound to the exact original credential commitment. Read-only confirmation can use a restored token only while the frozen actor and raw connection scope still match, current authority/credentials are claimed in the final transaction, native account/folder independently matches, and frozen receiver state plus exact native GET prove the original target. No second POST is issued. A changed token cannot dispatch a still-claimed creation. Known-none refusal returns before provider I/O.

Controlled creation/public/deletion/preparation/binding-authority gate: **36 passed**, 14 warnings, 66.52 seconds. Added changed-grant/still-claimed negative: **1 passed**, 11 deselected, 6 warnings, 17.22 seconds. All use scratch SQLite and doubled native/authentication boundaries. No live provider mutation or full-family acceptance. Known-none/expired-plan re-planning, remaining matrix, Full-profile editor/browser and final expanded/hosted gate remain open. Earlier canonical and fresh-process evidence retains its declared runtime.
