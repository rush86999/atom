# Current-main mutation declaration and assignment controls

Compared main `c5c59390d` with the previous static cut `26737dbd9`.
The [retained scanner](../oracle_inventory_main_26737dbd9/scanner.py) and
[independent parser](../oracle_inventory_main_26737dbd9/verify_parse_coverage.py)
each read the committed sources. Both cuts parsed all 419 selected files
without failure.

The [delta](delta.json) records 866 mutating HTTP declarations, up from 860.
The six additions are assignment questions and launch operations: intended
recipient, verified mailbox binding, and cancellation and reconciliation
for both ordinary and employee launches. Provider write-method declarations
remain at 313. The scanner's name-based markers increased from 379 to 383.

Four existing contract files passed 52 tests at this main cut. One opt-in
browser case was skipped by the default invocation and passed separately
with `ATOM_ASSIGNMENT_REPLY_BROWSER=1`. The selection was
`test_assignment_launch_request_cancellation.py`,
`test_assignment_launch_receipt_contract.py`,
`test_assignment_question_recipient.py`, and
`test_assignment_observation_binding.py`. The browser served the app UI
and used controlled mailbox responses.

The declaration count gives an audit inventory. The targeted tests cover
these bounded assignment paths. The result does not establish every
mounted mutation path, live mailbox delivery, or whole-app ORACLE acceptance.
