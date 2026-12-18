"""
Tests for OAuth state single-use / replay protection (core/oauth_state_manager.py).

The module advertises "Single-use only (consumed on validation)" but validate_state
previously never recorded consumed tokens — so the same state validated successfully
on every call within its TTL, opening a CSRF replay window on the Slack OAuth path.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from core.oauth_state_manager import OAuthStateManager


@pytest.fixture
def mgr():
    return OAuthStateManager(secret_key="test-secret-key-for-oauth-state")


class TestOAuthStateSingleUse:
    def test_state_cannot_be_validated_twice(self, mgr):
        """A state consumed on first validation MUST be rejected on replay."""
        state = mgr.generate_state(user_id="user-A")
        # First use: valid.
        result = mgr.validate_state(state, user_id="user-A", require_user_match=True)
        assert result["valid"] is True

        # Replay: must be rejected (consumed).
        with pytest.raises(ValueError, match="(?i)consumed|reused|replay|already been used"):
            mgr.validate_state(state, user_id="user-A", require_user_match=True)

    def test_distinct_states_each_validate_once(self, mgr):
        """Two different states each validate on their first use."""
        s1 = mgr.generate_state(user_id="u1")
        s2 = mgr.generate_state(user_id="u1")
        assert mgr.validate_state(s1)["valid"] is True
        assert mgr.validate_state(s2)["valid"] is True  # different token, not consumed

    def test_consumed_state_rejected_even_without_user_match(self, mgr):
        """Consumption is tracked by token, independent of the user-match flag."""
        state = mgr.generate_state(user_id="u1")
        mgr.validate_state(state)  # consume (no user match required)
        with pytest.raises(ValueError):
            mgr.validate_state(state)  # replay must still be rejected


@pytest.fixture
def oauth_db():
    """Scratch SQLite database with the real OAuth-related tables and FK checks."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from core.database import Base
    from core.models import (
        IntegrationToken,
        OAuthClient,
        OAuthToken,
        Tenant,
        User,
        UserStatus,
        Workspace,
    )

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(
        bind=engine,
        tables=[
            Tenant.__table__,
            Workspace.__table__,
            User.__table__,
            OAuthClient.__table__,
            OAuthToken.__table__,
            IntegrationToken.__table__,
        ],
    )

    session = sessionmaker(bind=engine)()
    tenant = Tenant(id="tenant-1", name="Tenant One", subdomain="tenant-one")
    session.add(tenant)
    session.flush()

    workspace = Workspace(
        id="workspace-1",
        tenant_id=tenant.id,
        name="Workspace One",
    )
    session.add(workspace)
    session.flush()

    user1 = User(
        id="user-1",
        tenant_id=tenant.id,
        workspace_id=workspace.id,
        email="user1@example.com",
        first_name="User",
        last_name="One",
        hashed_password="hash-user1",
        role="admin",
        status=UserStatus.ACTIVE,
        is_active=True,
    )
    user2 = User(
        id="user-2",
        tenant_id=tenant.id,
        workspace_id=workspace.id,
        email="user2@example.com",
        first_name="User",
        last_name="Two",
        hashed_password="hash-user2",
        role="admin",
        status=UserStatus.ACTIVE,
        is_active=True,
    )
    session.add_all([user1, user2])
    session.commit()
    try:
        yield {
            "session": session,
            "tenant": tenant,
            "workspace": workspace,
            "user1": user1,
            "user2": user2,
        }
    finally:
        session.close()
        engine.dispose()


def _mock_zoho_exchange(monkeypatch):
    from api import oauth_routes

    class _FakeOAuthHandler:
        def __init__(self, config):
            self.config = config

        async def exchange_code_for_tokens(self, code):
            return {
                "access_token": "zoho-access-token",
                "refresh_token": "zoho-refresh-token",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "ZohoBooks.full ZohoCRM.full",
                "api_domain": "https://www.zohoapis.com",
            }

    import core.privsec.token_encryption as token_encryption

    monkeypatch.setattr(oauth_routes, "OAuthHandler", _FakeOAuthHandler)
    monkeypatch.setattr(
        token_encryption,
        "encrypt_token",
        lambda token: f"encrypted-{token}",
    )
    monkeypatch.setenv("ATOM_OAUTH_SHARED_INTEGRATION_TOKENS", "false")
    return oauth_routes.ZOHO_OAUTH_CONFIG


@pytest.mark.parametrize("revoke_provider", ["zoho", "zoho_books"])
def test_zoho_callback_list_scoped_status_and_alias_revoke(
    oauth_db, monkeypatch, revoke_provider
):
    """Callback stores one grant; listing is canonical and user-scoped; revoke
    deactivates every alias row for that user without touching another user."""
    from api import oauth_routes
    from core.models import IntegrationToken, OAuthToken

    session = oauth_db["session"]
    tenant = oauth_db["tenant"]
    workspace = oauth_db["workspace"]
    user1 = oauth_db["user1"]
    user2 = oauth_db["user2"]
    zoho_providers = [
        "zoho",
        "zoho_books",
        "zoho_inventory",
        "zoho_crm",
        "zoho_workdrive",
    ]

    # User 2 has an expired active grant. If health were computed globally,
    # user 1's fresh grant below would incorrectly make user 2 look active.
    user2_grant = IntegrationToken(
        id="user-2-zoho",
        tenant_id=tenant.id,
        workspace_id=workspace.id,
        user_id=user2.id,
        provider="zoho",
        access_token="encrypted-user2",
        expires_at=datetime.now(timezone.utc) - timedelta(hours=2),
        status="active",
        scope="ZohoCRM.full",
    )
    session.add(user2_grant)
    session.commit()

    config = _mock_zoho_exchange(monkeypatch)
    result = asyncio.run(
        oauth_routes._handle_callback_logic(
            "zoho", "test-code", config, None, session, user=user1
        )
    )
    assert result["access_token"] == "zoho-access-token"
    assert session.query(OAuthToken).count() == 0

    user1_rows = session.query(IntegrationToken).filter_by(user_id=user1.id).all()
    assert {row.provider for row in user1_rows} == set(zoho_providers)
    assert {row.status for row in user1_rows} == {"active"}

    current = {"user": user1}

    async def _fake_current_user(request, db=None, **kwargs):
        return current["user"]

    monkeypatch.setattr(oauth_routes, "get_current_user", _fake_current_user)

    listing = asyncio.run(
        oauth_routes.list_oauth_tokens(
            request=None, provider=None, current_user=user1, db=session
        )
    )
    assert [item["provider"] for item in listing["integrations"]] == ["zoho"]
    assert listing["integrations"][0]["status"] == "active"

    current["user"] = user2
    user2_listing = asyncio.run(
        oauth_routes.list_oauth_tokens(
            request=None, provider=None, current_user=user2, db=session
        )
    )
    assert [item["provider"] for item in user2_listing["integrations"]] == ["zoho"]
    assert user2_listing["integrations"][0]["status"] == "expired"

    current["user"] = user1
    revoked = asyncio.run(
        oauth_routes.revoke_oauth_token(
            revoke_provider, request=None, current_user=user1, db=session
        )
    )
    assert revoked["status"] == "success"
    session.expire_all()

    user1_statuses = {
        row.provider: row.status
        for row in session.query(IntegrationToken).filter_by(user_id=user1.id)
    }
    assert user1_statuses == {provider: "revoked" for provider in zoho_providers}
    assert session.query(OAuthToken).count() == 0
    assert (
        session.query(IntegrationToken).filter_by(id=user2_grant.id).one().status
        == "active"
    )

    after_revoke = asyncio.run(
        oauth_routes.list_oauth_tokens(
            request=None, provider=None, current_user=user1, db=session
        )
    )
    assert [item["provider"] for item in after_revoke["integrations"]] == ["zoho"]
    assert after_revoke["integrations"][0]["status"] == "revoked"

    current["user"] = user2
    user2_after = asyncio.run(
        oauth_routes.list_oauth_tokens(
            request=None, provider=None, current_user=user2, db=session
        )
    )
    assert user2_after["integrations"][0]["status"] == "expired"


def test_callback_rolls_back_partial_integration_tokens_on_failure(
    oauth_db, monkeypatch
):
    """IntegrationToken persistence errors fail the callback and roll back."""
    from fastapi import HTTPException

    import core.privsec.token_encryption as token_encryption
    from api import oauth_routes
    from core.models import IntegrationToken, OAuthToken

    session = oauth_db["session"]
    user1 = oauth_db["user1"]
    config = _mock_zoho_exchange(monkeypatch)

    calls = {"count": 0}

    def _failing_encrypt(value):
        calls["count"] += 1
        if calls["count"] >= 3:
            raise RuntimeError("integration token persistence failed")
        return f"encrypted-{calls['count']}"

    monkeypatch.setattr(token_encryption, "encrypt_token", _failing_encrypt)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            oauth_routes._handle_callback_logic(
                "zoho", "test-code", config, None, session, user=user1
            )
        )
    assert exc_info.value.status_code == 500
    assert calls["count"] == 3

    session.expire_all()
    assert session.query(IntegrationToken).filter_by(user_id=user1.id).count() == 0
    assert session.query(OAuthToken).filter_by(user_id=user1.id).count() == 0
