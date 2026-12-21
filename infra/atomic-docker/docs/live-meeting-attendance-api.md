# Meeting attendance API

The [Meetings router](../../../backend/api/meeting_routes.py) tracks records
for the signed-in user. Use the API base URL for your installation.

| Method | Path | Operation |
| --- | --- | --- |
| POST | `/api/meetings/attendance` | Create a record with a required `task_id` |
| GET | `/api/meetings/attendance` | List your records |
| GET | `/api/meetings/attendance/{task_id}` | Read a record |
| PATCH | `/api/meetings/attendance/{task_id}` | Update fields such as `current_status_message` |
| DELETE | `/api/meetings/attendance/{task_id}` | Remove a record |

An example creation body for a disposable test account follows.

```json
{"task_id": "sample-01", "current_status_message": "Planned"}
```

The status is supplied by the caller. It cannot establish that anyone
joined a call. The old attendance worker’s start and stop commands are
outside this API.

[Setup](live-meeting-attendance-setup.md) · [Verify a record](manual_testing/live_meeting_attendance_tests.md)
