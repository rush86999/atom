# Canvas detach atomic decision

Source `4e9011932` generalizes the existing sealed attachment transaction for a distinct detach action. Current actor, canonical Canvas, scoped old/proposed hire, exact context/presence, Canvas audit and receipt share one commit. GET recovers only the original receipt. Rollback preserves presence/binding; later reattachment survives an original detach replay. Contextless legacy detach creates no context. Leave notification is separate best effort after confirmation, not an outbox or physical stop.

Four original public negatives fail; the expanded40-control detach/attach/presence gate passes on both interpreters. These synthetic SQLite/API gates do not qualify parallel coordination routes, frontend detach transport, served UI, background correction, PostgreSQL, multi-worker behavior or whole-app completion. Original negatives remain retained. No live model/provider/account or deployment action.
