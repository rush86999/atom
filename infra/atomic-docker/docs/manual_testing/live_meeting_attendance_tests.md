# Check a meeting attendance record

Use an isolated test workspace and the [attendance API](../live-meeting-attendance-api.md).
Choose a new fictional task ID. Stop if creation fails or the ID is in use.
Only edit and remove the record created by this check.

1. Create a record with status text `Planned`. Expect HTTP 201.
2. List records and locate your new task ID.
3. Update that ID with `{"current_status_message": "Reviewed"}`. Expect HTTP 200.
4. Fetch the record again. Confirm the saved message is `Reviewed`.
5. Delete the test record. Expect HTTP 200.
6. Fetch the same ID again. Expect HTTP 404.

This checks persistence across requests. It does not exercise meeting
attendance by a bot, microphone access, transcription or publishing.
