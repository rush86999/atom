# Paused-job SDK session authentication

At source `76468ad12`, shared AgentJobWaitPanel job reads, authorized-source reads and answers reuse the existing origin-aware API credential selector. A cookie-backed SDK session needs no local-storage token. Absent credentials no longer create an empty Bearer header. Original job/question identity, current-server authorization and no automatic answer resend remain intact. Generation guards cancel dispatch after unmount while credentials are loading.

## Evidence

- Original cookie-only failure at `4cd04e385`: expected session credential, received empty Bearer; the new test was uncommitted at reproduction. Original log and status retained.
- Focused shared panel/auth selection: 50 passed.
- Canvas and Agents consumer selection: 165 passed.
- TypeScript: exit 0, no emitted files.
- The pre-existing double-click control now awaits asynchronous credential selection before counting exactly one POST; its final one-POST assertion is retained.
- Six new controls cover cookie-only read/answer/source selection, no empty credential, and unmount during read/answer credential lookup.

These are controlled UI/transport tests, not a served browser, real-account login, day-scale recovery, PostgreSQL or whole-app acceptance. Separate paused-answer browser verification remains open. No model/provider/account/credential operation or deployment occurred. Parent runtime PR #1099 remains unchanged; this is part of stacked web PR #1100.
