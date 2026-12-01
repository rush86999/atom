# Public state operation negative

Source `6664e2a48`, Python3.11: two failures in11.76s. Real mounted public route and scratch SQL, controlled authenticated identity. No provider/model, live database or browser call.

The request carries an operation identity, but the current state route ignores it. After the first successful update a peer commits different state. Replaying the original request returns200 and overwrites that peer. Two matching writes also leave zero AuditLog receipts. These are unrepaired findings, not acceptance. Original scratch databases and failure log are retained.

Run the retained probe from backend with TESTING=1, a new scratch DATABASE_URL, pytest plugins no:randomly/no:rerunfailures, and a unique basetemp. Never reuse the retained negative world. Existing185-control gates do not cover this original-operation contract.
