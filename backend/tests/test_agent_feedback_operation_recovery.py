"""Original feedback intent is inspected without issuing a second mutation."""
from sqlalchemy import event
from tests.test_agent_feedback_authority_contract import feedback_world
from tests.test_agent_feedback_transaction_contract import world, post, state


def test_original_operation_has_a_read_only_recovery_boundary(world):
    response = post(world)
    assert response.status_code == 200, response.text
    before = state(world)
    writes = []
    with world.Session() as db:
        engine = db.get_bind()
    def observe(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().split(None, 1)[0].upper() in {"UPDATE", "INSERT", "DELETE", "REPLACE"}:
            writes.append(statement.split(None, 1)[0])
    event.listen(engine, "before_cursor_execute", observe)
    try:
        recovered = world.client.get("/api/agents/own-agent/feedback/operations/one")
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["data"]["verification"]["status"] == "already_applied"
    assert recovered.json()["data"]["feedback_id"] == response.json()["data"]["feedback_id"]
    assert writes == []
    assert state(world) == before
