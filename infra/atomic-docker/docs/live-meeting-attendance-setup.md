# Meeting attendance records

Atom can store a status for a meeting task. For example, a workflow can
record “Planned” and later update the same task to “Reviewed”. Saving a
record does not join a meeting, capture audio or generate a transcript.

## Getting started

1. Start Atom using the [Docker Compose guide](../../../docs/deployment/DOCKER_DEPLOYMENT.md).
2. Open the running API’s `/docs` page and look for **Meetings**. Use an
   authenticated test account and a fictional task ID.
3. Follow the [record API](live-meeting-attendance-api.md) and
   [readback check](manual_testing/live_meeting_attendance_tests.md).

## Older installations

The former attendance worker and its Compose file are absent from this
tree. Skip the old worker installation and audio-device instructions.
The default Compose setup already uses host port 8001 for Atom’s API.
Do not start a second service there.
