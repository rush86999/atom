# Actual one-hour password-reset expiry — December 2, 2026

Local bounded proof; evidence publication/hosted review pending. This closes no whole goal and changes no product code. Preserve143original claim identities,18canonical goals,111/123historical functional result and app_complete:false.

## What actually ran

At source `f73ef5f845f1`, one synthetic account used the canonical registry-loaded authentication router plus the ordinary mobile router. The public recovery API issued a real reset credential at06:19:18UTC with stored expiry07:19:18UTC. Three actual worker processes handled issuance, near-expiry verification and the final expired/fresh controls. The application worker was stopped during the hour; no model polling was used.

| Boundary | Observed result |
|---|---|
| Issuance | Public request200, initial verification valid; digest at rest; raw token absent from response |
| Before expiry | Verification valid36.650738seconds before stored expiry |
| After expiry | Verification invalid9.958286seconds after expiry; reset400 |
| Expired attempt effect | Credential and unused token unchanged before the later fresh positive |
| Fresh positive | New token successfully reset only the synthetic account; verification status verified |
| Duplicate | Second use of the fresh token400; intended new credential preserved |
| Actual elapsed time | 3610.010593monotonic seconds; UTC and monotonic windows independently checked |
| Final readonly SQL | 1user/1workspace/1tenant/2reset-token rows, unchanged member/current scope |

The later legitimate reset marks other outstanding links used; this explains both final used flags and is not an effect of the earlier expired attempt. Full source/artifact references and an independent public-report verifier are in the [packet](../acceptance/evidence/password_reset_real_hour_f73ef5f84/README.md). The actual executed source's entire tree equals merged main `0f1b4d81f`, as independently checked at #1115 merge.12source/12artifact references bind the packet before later documentation commits.

## Controlled seams and limits

Only the SQL dependency was redirected to new owned scratch storage. SMTP readiness/delivery and the application URL were doubled, and outbound TCP was denied. No datetime, expiry, elapsed-time or sleep acceleration was applied. This is anonymous public recovery-route behavior for a seeded synthetic account, not a browser, sign-in, live-email, IdP, full-main-lifespan, production credential or whole-auth acceptance. No role/profile/permission/budget gate changed. Python3.11performed this real-time campaign; shipping compatibility remains unchanged.

The first setup failed on a missing sparse-checkout middleware import before any database or token existed. Its records remain intact. The second setup issued the only campaign credential; no clock was restarted or world reseeded. Original databases, script bytes, private credential state and full reports remain protected outside Git.

Public JSON is explicitly derived where long identifiers are shortened; the near-expiry report is exact original bytes. Public harnesses are explicitly DERIVED: source root/pin resolution/forwarding differs from the retained executed scripts, while timing/API/SQL assertions are unchanged. Do not label derived harnesses as executed-byte evidence. Reproduction requires an entirely new private world and a real hour; never run against the historical packet or either retained world.

## Original goal mapping

Goal1's actual-hour expiry criterion now has this narrowly scoped local proof. SSO/live IdP, rate-limit breadth, external email delivery and current full account/browser lifecycle remain separately unqualified. Other dated goal-map observations retain their own source and limits. The separate real48hour information-wait trial must not be rearmed or treated as complete before its original December3 21:34UTC boundary.
