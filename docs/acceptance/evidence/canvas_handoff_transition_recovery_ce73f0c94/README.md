# Handoff original transition recovery

At ce73f0c94, successful accept/reject originals could not be recovered by the new GET operation endpoint: mutation-only receiving-agent validation ran before the read-only receipt lookup. Both exact public probes returned422 after one durable transition, one audit receipt and one notification.

Source ba8002d02 requires agent_id only for writes. Recovery uses the sealed receipt, current actor/source/result checks and original operation; the same two probes pass onPython3.11. Existing three accept/reject/complete replay controls also assert GET recovery, with no new mutation/notification. Fixed run started from a dirty ce73 worktree; all9 recorded bytes match ba8002d02, not ce73. Original negative SQL/logs/JUnit are retained privately; published logs are labeled semantic extracts. Broader matrix, legacy comparison and hosted qualification remain open. No model/provider execution or whole-app acceptance.
