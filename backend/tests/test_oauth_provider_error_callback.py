"""Public OAuth callback outcomes for a valid provider error response."""

import pytest
from core.models import IntegrationToken, OAuthToken

from tests.test_round88_oauth_token_binding import client, db, users

def test_provider_error_redirects_without_exchanging_or_exposing_details(client, monkeypatch):
    from api import oauth_routes

    async def unexpected_exchange(*args, **kwargs):
        pytest.fail("A provider error must not exchange a code")

    monkeypatch.setattr(oauth_routes, "_handle_callback_logic", unexpected_exchange)
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3210")
    state = oauth_routes._build_state("microsoft", "member-user-2")
    callback = "/api/v1/auth/oauth/microsoft/callback"
    response = client.get(
        callback, params={
            "state": state, "error": "invalid_request",
            "error_description": "internal provider diagnostic",
        }, follow_redirects=False,
    )
    assert response.status_code == 307
    assert response.headers["location"] == (
        "http://localhost:3210/oauth/error?provider=microsoft&reason=provider_rejected"
    )
    assert client.get(
        callback, params={"state": "invalid", "error": "access_denied"},
        follow_redirects=False,
    ).status_code == 401
    assert client.get(
        callback, params={"state": state}, follow_redirects=False,
    ).status_code == 400
    assert client.atom_db.query(OAuthToken).count() == 0
    assert client.atom_db.query(IntegrationToken).count() == 0
