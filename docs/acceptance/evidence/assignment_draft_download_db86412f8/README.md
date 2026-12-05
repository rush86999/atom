# Assignment email draft download

[PR #1219](https://github.com/rush86999/atom/pull/1219) at `db86412f8`
gives the original assignment owner a text download of the applied email
draft's subject and body. It checks the saved revision and digest. The
download action invokes no email provider.

The controlled API tests passed for the owned assignment and the historical
unattributed assignment. A same-workspace peer received 404, and a modified
draft body failed the integrity check. The served browser downloaded exactly
the 702 bytes returned by the owner API and found one download action after
reload. The test records zero outbound sends. The 21 front-end component
tests and the TypeScript check passed.

Apply [the browser-only overlay](browser-probe.patch) with
`git apply --unidiff-zero` against the pinned source. With frontend
dependencies installed, run `tests/test_assignment_routes.py` from the
backend with `-k bounded_taught_method_job_with_wait_and_draft`. The
browser uses fixture-controlled identity and synthetic source text.
