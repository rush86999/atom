Original partial and cancelled outcome binding

Correct canonical transport controls fail4/4 at976c85ec8: partial/all-failed/cancelled outcomes had zero final receipts. First fixture attempt at98b895567 also failed4/4, but mixed missing dispatcher status restoration with a wrong cancellation Job mapping; retained separately, not used as product proof.

The runtime working bytes recorded by source-proof.json pass all16 canonical controls on Python3.11, without edits during capture; the containing repair commit preserves those exact blobs. Terminal partial, failure and cancellation now use the same exact-row parent/child/admission claims and sealed final receipt as success. Absent executions remain absent; remaining children stay unstarted; replay never retries failed work. Parent admission refuses a terminal root; material is rechecked after claims. No new schema, execution engine or automatic retry.

Prior full28 gate passed both3.11/3.14 (linked previous packets). The new terminal extension still requires3.14 and public-route/wait/affected/hosted qualification. Original failed SQL worlds/logs/JUnit and all raw passing captures remain locally retained. No whole-family or whole-app acceptance.
