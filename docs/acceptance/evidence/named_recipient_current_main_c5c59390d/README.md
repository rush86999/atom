# Current-main named question recipient and restart

Two existing controls passed on main `c5c59390d` with Python 3.11 in isolated
SQLite worlds.

- `test_assignment_question_recipient_browser.py`, with
  `ATOM_ASSIGNMENT_LAUNCH_BROWSER=1`: the owner asked a named workspace member
  in the normal UI. The member opened the exact task and question from the
  in-app notification, answered, and reloaded the original task. The accepted
  answer remained on that task and the database contained one task and one
  notification. [Browser result](browser-proof.json).
- `test_assignment_question_recipient_restart.py`: after a process exited
  following the accepted answer, a fresh process resumed the original scoped
  task. The quote result was 90.00. A third process replayed the response and
  observed the same task, question, notification and operation list.

The initial browser invocation was refused because its checkout still had a
prior build directory. The passing retry used a fresh checkout of the same
source.

The browser uses fixture-controlled identity and a served UI and API. The
restart uses controlled application work. Both record zero outbound sends.
They cover in-app coordination and recovery. Live third-party delivery,
actual elapsed days and broader autonomous work remain separate goals.
