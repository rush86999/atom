# Shared task writer preserves caller transaction ownership

Goal14 / Goal15 bounded successor, based on frozen #1111 source65071ae675cf. The original143claims/18goals and app_complete:false remain unchanged.

## Measured defect

A real mounted Tasks router with scratch SQLite and controlled authenticated-user dependency accepted POST /api/v1/tasks with HTTP200 and committed an unrelated dirty User.first_name edit in the supplied Session. The caller had not chosen to commit it. The retained failure is /private/tmp/atom-task-caller-ownership-probe-20261202/pytest.log and its executed test_probe.py. No live database or user was used.

## Contract and mechanism

Before resolving authority, autoflushing, claiming, committing or rolling back, create_user_task, update_user_task and delete_user_task reject an existing caller-owned write transaction. Reuse core.orm_transaction_ownership.caller_has_orm_writes and the existing explicit atom_uncommitted_writes marker; add no transaction engine or SQL parser. Raise TaskCallerTransactionError outside rollback-capable handlers. The public Tasks API reports409/CALLER_TRANSACTION_PENDING. The owner retains its dirty/new/deleted/flushed/SQL work and alone decides whether to commit it.

Neighborhood: ordinary nav Tasks create/update/delete; atom_agent_endpoints.handle_task_intent; ChatOrchestrator's fresh-session local task creation; shared Project actor claim consumers. Read-only task methods and the actor-claim helper do not change. Existing fresh-session chat callers remain ordinary supported writes; an embedded caller with pending writes receives the existing task-error non-success path instead of having its work committed implicitly.

## Decisive controls

Create/update/delete each run with dirty, already-flushed, new-object, deleted-object, bulk-DML and text-DML caller work. Every refusal has zero commit/rollback events, leaves the transaction open, preserves pending object state, and lets the caller commit afterward. Only the original task remains, unchanged. Existing normal CRUD, chat durability/idempotency and Project authority/recovery controls run alongside these18cases on Python3.11/3.14.

## Explicit limits

This is transaction ownership, not complete task-family ORACLE. UserTask update/delete exact-prior CAS, durable operation receipts, retained browser task-save recovery and PostgreSQL/multi-worker qualification remain separate unfinished boundaries. No profile/permission widening, model/provider call, migration, live account action or deployment is part of this repair. The actual48hour trial retains its independent source, database, deadline and running supervisor.
