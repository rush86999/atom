# Microsoft365 subscription target and diagnostic safety

Runtime `3f6debc5fb5456a4825446fd69831ee3a16c3cdf` is based on main `b28ea5c7e`; it imports no unfinished workflow-source runtime.

Raw interpolation let an identifier such as `sub/part?x=y#fragment` alter the actual HTTP path/query. Renewal/deletion now encode the exact opaque target as one path segment and refuse invalid targets before transport. Create/renew/delete failures use constant messages and retain safe HTTP codes; provider exception/body/query material is excluded from mutation results and logs. Ordinary successes and204 responses retain their shapes.

Before:17 failed/2 passed on current-main target/exception probes, plus4 real-wire failures. A further4 response-privacy probes failed against the first repair and were frozen before sealing results. After:**27 native controls+67 CI-preservation controls passed**,625 real-shell variants deselected locally,5 warnings,25.22s. Existing subscription callers:**12 passed** in18.21s.

The CI gate is registered once on the existing isolated lane; command/environment/order ledgers match. The first registration missed an ordering-reference row; both caught preservation failures are retained privately and the corrected controls pass. No baseline test, required lane or aggregate condition was dropped. Hosted CI owns the real-shell variants and must pass at the exact pushed head before merge.

Transport is mocked or served by an owned loopback HTTP fixture. No live Graph, provider/model, account, credential, spend, send, download or deployment operation. Broader workflow/source acceptance remains separate. Original logs stay private; this packet contains safe summaries and reproducible commands.
