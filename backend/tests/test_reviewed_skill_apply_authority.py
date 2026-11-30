"""Public apply boundary: current actor must survive entry-to-write races.

Only auth transport and import scanner are doubled. Real route, reviewed
candidate, DB rows and package generation; no generated skill execution.
"""
import pytest

from core.models import Skill, SkillExecution, User
from tests.test_reviewed_improvement_apply import env as memory_env
from tests.test_reviewed_executable_skill import (
    review_env, _autodev_client, _pending_candidate,
)


@pytest.fixture()
def _reviewed_env(memory_env, tmp_path):
    """Own file-backed world: peer sessions use independent connections."""
    import copy
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.orm import sessionmaker
    from core.database import Base

    engine = create_engine("sqlite:///" + str(tmp_path / "apply-authority.db"),
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    env = {**memory_env, "engine": engine, "factory": factory, "db": db}
    for name in ("tenant", "workspace", "agent", "user"):
        original = memory_env[name]
        row = type(original)(**{
            col.key: copy.deepcopy(getattr(original, col.key))
            for col in inspect(type(original)).column_attrs})
        db.add(row)
        env[name] = row
    db.commit()
    try:
        yield env
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
@pytest.mark.parametrize("change", [None, "disabled", "demoted", "suspended", "tenant", "workspace", "deleted"])
def test_current_actor_at_apply_boundary(review_env, monkeypatch, surface, change):
    from api import autodev_review_routes as routes

    env = review_env
    candidate = _pending_candidate(env, name="authority_boundary")
    client = _autodev_client(env, user=env["user"])
    reviewed = client.post(f"/api/autodev/skills/{candidate.id}/approve")
    assert reviewed.status_code == 200, reviewed.text
    original = routes.apply_reviewed_skill
    observed = []

    async def race(db, row, **kwargs):
        # Route authorization has completed. Release its read snapshot, then
        # commit the peer authority change before the production consumer.
        db.rollback()
        if change:
            with env["factory"]() as peer:
                actor = peer.get(User, "reviewer")
                if change == "disabled": actor.is_active = False
                elif change == "demoted": actor.role = "member"
                elif change == "suspended": actor.status = "suspended"
                elif change == "tenant": actor.tenant_id = "changed-tenant"
                elif change == "workspace": actor.workspace_id = "changed-workspace"
                elif change == "deleted": peer.delete(actor)
                peer.commit()
        observed.append(True)
        return await original(db, row, **kwargs)

    monkeypatch.setattr(routes, "apply_reviewed_skill", race)
    response = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert observed == [True], response.text
    env["db"].expire_all()
    if change:
        assert response.status_code in (403, 409), response.text
        assert env["db"].query(Skill).count() == 0
        assert env["db"].query(SkillExecution).count() == 0
        assert not list(env["tmp_path"].rglob("SKILL.md"))
        env["db"].refresh(candidate)
        assert candidate.validation_status == "validated"
    else:
        assert response.status_code == 200, response.text
        assert response.json()["data"]["status"] == "promoted"
        assert env["db"].query(Skill).count() == 1
        assert list(env["tmp_path"].rglob("SKILL.md"))


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
def test_peer_demotion_between_authority_read_and_claim(review_env, surface):
    from sqlalchemy import event
    env = review_env
    candidate = _pending_candidate(env, name="claim_race")
    client = _autodev_client(env, user=env["user"])
    assert client.post(f"/api/autodev/skills/{candidate.id}/approve").status_code == 200
    fired = []

    def peer_before_claim(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE users SET id=") and not fired:
            fired.append(True)
            with env["factory"]() as peer:
                peer.query(User).filter(User.id == "reviewer").update(
                    {"role": "member"}, synchronize_session=False)
                peer.commit()

    event.listen(env["engine"], "before_cursor_execute", peer_before_claim)
    try:
        response = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    finally:
        event.remove(env["engine"], "before_cursor_execute", peer_before_claim)
    assert fired == [True]
    assert response.status_code == 403, response.text
    env["db"].expire_all()
    assert env["db"].get(User, "reviewer").role == "member"
    assert env["db"].query(Skill).count() == 0
    assert env["db"].query(SkillExecution).count() == 0
    assert not list(env["tmp_path"].rglob("SKILL.md"))


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
def test_promoted_replay_rechecks_current_user(review_env, surface):
    env = review_env
    candidate = _pending_candidate(env, name="replay_authority")
    client = _autodev_client(env, user=env["user"])
    assert client.post(f"/api/autodev/skills/{candidate.id}/approve").status_code == 200
    first = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert first.status_code == 200, first.text
    packages = {str(p): p.read_bytes() for p in env["tmp_path"].rglob("SKILL.md")}
    with env["factory"]() as peer:
        peer.query(User).filter(User.id == "reviewer").update(
            {"is_active": False}, synchronize_session=False)
        peer.commit()
    replay = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert replay.status_code == 403, replay.text
    assert env["db"].query(Skill).count() == 1
    assert env["db"].query(SkillExecution).count() == 1
    assert {str(p): p.read_bytes() for p in env["tmp_path"].rglob("SKILL.md")} == packages
