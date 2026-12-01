# Current-principal attached-hire read

Intermediate source0c64f5c1e. Public read negative3failures/1valid twin (4.46s):
inactive principal still reads, corrupt foreign-workspace legacy presence leaks
hire metadata, and presence in a mismatched Canvas tenant is returned.
The read now resolves current User, reuses Canvas authority and the shared Agent
SQL predicate, filters actual Canvas tenant, and rechecks actor/source before
return. Shared/null Personal hires stay visible. It commits nothing and creates
no new receipt. Attachment responses use the same SQL filters. Bare internal
helper callers retain existing defaults and are explicitly still unqualified.

31 read/attachment/presence controls pass on3.11 (33.39s) and3.14 (34.40s),
source frozen and matched to Git. Original negative world remains. Positive SQL
copies are reproducible and may be reclaimed only after packet retention/proof.

Other read consumers, detach, UI original intent/recovery, other context receipts,
background learning and served UI/baseline comparisons remain open. No new
permission engine/table, live model/provider/WS, deployment, PostgreSQL/multiworker
or whole-app qualification is claimed.
