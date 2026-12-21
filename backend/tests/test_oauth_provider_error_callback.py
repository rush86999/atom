"""Public OAuth callback outcomes for a valid provider error response."""

import hashlib
import hmac
import time

import pytest
from core.models import IntegrationToken, OAuthToken

from tests.test_round88_oauth_token_binding import client, db, users


def _expired_state(provider="microsoft", user_id="member-user-2"):
    from api import oauth_routes

    payload = f"oauth_v1:{provider}:{user_id}"
    nonce = "synthetic-expired-state"
    exp = str(int(time.time()) - 1)
    sig = hmac.new(
        oauth_routes._state_hmac_key(),
        f"{payload}:{nonce}:{exp}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}:{nonce}:{exp}:{sig}"


def test_expired_state_browser_navigation_redirects_safely_without_exchange(client, monkeypatch):
    from api import oauth_routes

    async def unexpected_exchange(*args, **kwargs):
        pytest.fail("An expired state must not exchange a code")

    monkeypatch.setattr(oauth_routes, "_handle_callback_logic", unexpected_exchange)
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3210")
    state = _expired_state()
    callback = "/api/v1/auth/oauth/microsoft/callback"
    response = client.get(
        callback,
        params={
            "state": state,
            "code": "synthetic-code",
            "error": "invalid_request",
            "error_description": "sensitive provider diagnostic",
        },
        headers={
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Sec-Fetch-Mode": "navigate",
        },
        follow_redirects=False,
    )
    assert response.status_code == 307
    assert response.headers["location"] == (
        "http://localhost:3210/oauth/error?provider=microsoft&reason=connection_expired"
    )
    assert "sensitive" not in response.headers["location"]
    assert "synthetic-code" not in response.headers["location"]
    assert client.atom_db.query(OAuthToken).count() == 0
    assert client.atom_db.query(IntegrationToken).count() == 0


def test_expired_state_api_clients_keep_exact_401(client, monkeypatch):
    from api import oauth_routes

    async def unexpected_exchange(*args, **kwargs):
        pytest.fail("An expired state must not exchange a code")

    monkeypatch.setattr(oauth_routes, "_handle_callback_logic", unexpected_exchange)
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3210")
    state = _expired_state()
    callback = "/api/v1/auth/oauth/microsoft/callback"
    for headers in (
        {"Accept": "*/*"},
        {"Accept": "*/*", "Sec-Fetch-Mode": "navigate"},
        {"Accept": "text/html"},
        {"Accept": "application/json", "Sec-Fetch-Mode": "navigate"},
    ):
        response = client.get(
            callback,
            params={
                "state": state,
                "error": "access_denied",
                "error_description": "internal provider diagnostic",
            },
            headers=headers,
            follow_redirects=False,
        )
        assert response.status_code == 401
        assert response.json() == {"detail": "Could not validate credentials"}
        assert "location" not in response.headers
    assert client.atom_db.query(OAuthToken).count() == 0
    assert client.atom_db.query(IntegrationToken).count() == 0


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
