# Atom API overview

## Check your backend

Start Atom with the [Quick Start](../getting_started/quick-start.md). Its
default backend listens on port 8001. If you use a different port or a hosted
installation, substitute the API address for that deployment.

These two requests require no model key and start no assignments.

```sh
ATOM_API=http://localhost:8001
curl --fail --show-error "$ATOM_API/alive"
curl --fail --show-error "$ATOM_API/health/ready"
```

The first checks that the process responds. The second checks readiness.
If the first succeeds and the second fails, inspect the readiness response
and backend logs before starting work. A successful readiness check alone
does not verify a model subscription or a connected business account.

## Find the routes in your build

Open any of these paths on the same backend.

| Path | Use |
| --- | --- |
| `/api/v1/redoc` | Browse request and response formats. |
| `/api/v1/docs` | Inspect operations and try requests against that server. |
| `/api/v1/openapi.json` | Download the machine-readable schema for the running build. |

The documentation prefix is separate from each operation's path. For example,
search the schema for `/api/assignments/{run_id}`. Use that exact path with
a run ID from your workspace. Adding another `/api/v1` would change the URL.
Access depends on your signed-in account, workspace and enabled features.

## Review an assignment

Use the **Assignments** page to open an existing run and inspect **Read history**.
For an authorized API client, `GET /api/assignments/{run_id}` retrieves the
assignment and its operation history. Check which source was read and which
operation failed before deciding what to do.

The interactive documentation sends real requests to the selected server.
A disposition records a review decision. A retry starts another attempt.
For read-only testing, stop at the history and leave those actions untouched.
See [assignment read reviews](README.md#assignment-read-reviews) for the
operation ID and correction requirements.
