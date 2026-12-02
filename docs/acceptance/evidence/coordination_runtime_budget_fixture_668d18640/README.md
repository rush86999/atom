# Runtime parent budget-fixture CI repair

Hosted runtime PR #1101 at `0b37a6947f49` failed the real MCP/budget lane: 141 passed, one constructor-bypassed GenericAgent fixture raised AttributeError for tenant_id. The real constructor always sets that attribute from the registry. The exact failure reproduced locally unchanged before repair; its original log and world remain retained.

Source `668d18640214` restores the fixture tenant and asserts the budget-denial coroutine was awaited once, preserving the real execute/return path. Production source, scope checks, budget policy and test selection are unchanged. All four exact CI files pass 142/142 on Python3.11 and Python3.14, with monitored source unchanged.

Fresh hosted checks are required on the final pushed head; the old failure is not waived and earlier green checks are not inherited. This does not qualify live model/provider, real multi-day operation, deployment or whole-app completion.
