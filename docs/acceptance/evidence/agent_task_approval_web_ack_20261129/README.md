# Prompt web task approval acknowledgement — bounded checkpoint

Product source `d61fda5f1554`, based on PR1085 evidence `0a867f2f3b7e`. This does not close the full web journey or any whole-app goal.

Both mounted decision implementations previously held the response until controlled model completion. An actual Next widget replay at `73e6d8167556` confirmed the saved approval and running original job while the review banner remained visible and no response had arrived. Original private logs, screenshots and scratch databases are retained.

The web consumers now use the existing durable winning-claim/registered-owner acknowledgement. Direct completion-awaiting callers and unrelated workflow/checkpoint consumers retain their behavior. The widget handles both actual API envelopes, disables duplicate intent and automatic POST retry, says the original task is continuing rather than complete, and gives reconciliation guidance after lost confirmation.

Qualification:92 affected backend controls on Python3.11;44 bridge/checkpoint controls on3.14 at the backend-identical preceding checkpoint;4 focused widget controls; TypeScript clean. The actual widget/continuing-copy replay passes at the product source with6,767 monitored files unchanged. The response and banner clearing precede transport release, the job remains running with zero completed model calls, and release produces one result on the original job/execution. Seeded session and model transport are controlled; chat history is outside this mounted fixture.

The existing approval-filtered widget selection has7 failures/1 pass on both exact base and the first repair; exact failure IDs are retained. These are disclosed fixture gaps, not waived or counted as passing. The two prior late-fault final-outcome assertions remain through the completion-awaiting shared service because an early web ACK cannot certify a later outcome.

Remaining:original-job progress/reload, caller-loss and broader unknown/negative UI twins; expanded cross-version qualification and final hosted review. No live auth/provider/model, PostgreSQL/soak, deployment or app-completion claim. No raw logs or credentials are published. Source identity uses short Git object prefixes; inspect the containing commit for exact objects.
