# Backend architecture

The [FastAPI application](../../backend/main_api_app.py) registers the API routers. Start with the [API reference](API_REFERENCE.md) for public requests and responses. The [current goal map](../engineering/CURRENT_GOAL_MAP_2026_11_17.md) records which product journeys have been verified.

## Request paths

| Area | Where to start |
| --- | --- |
| Authentication | [Authentication routes](../../backend/api/auth_routes.py) |
| Durable assignments | [Assignment routes](../../backend/api/assignment_routes.py) and the [assignment executor](../../backend/core/assignment_executor.py) |
| Workflow execution state | [Execution state manager](../../backend/core/execution_state_manager.py) |
| Database setup and sessions | [Database module](../../backend/core/database.py) and the [session guide](DATABASE_SESSION_GUIDE.md) |

For an assignment request, start at the router to inspect how it resolves the caller, validates the request, and returns the public response. Follow the executor for durable step transitions and continuation. In the [October 30 recovery campaign](../acceptance/LONG_RUNNING_AND_TEACHING_COVERAGE_2026-10-30.md), the original assignment retained a completed source read across a backend restart and resumed after a reply matching its saved correlation ID.

## Debugging a durable operation

Use the assignment run ID with `GET /api/assignments/{run_id}`. For a workflow template execution, use its execution ID with `GET /api/workflow-templates/executions/{execution_id}/status`. These endpoints return the caller-scoped public status. Operators investigating persistence can trace the corresponding record through the service code above. If the operation is waiting, check the outstanding question and correlation before submitting a continuation. A repeated request should be evaluated against the original operation and the caller's current authority. Consult the goal map for the evidence limits of the particular operation before treating one recovery scenario as coverage for another.
