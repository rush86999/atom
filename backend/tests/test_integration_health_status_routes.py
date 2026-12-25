"""Tests for the real integration status routes (connection-status + health-status).

The health dashboard must never report "healthy" from the legacy stubs
(integration_health_endpoints.py hardcodes configured=True for every
provider). These tests pin the real semantics:

- no connection/credential             -> status "not_connected"
- connected, credential not exercisable -> status "connected" (unverified)
- connected, live provider call fails   -> status "unreachable" (+ error)
- connected, live provider call works   -> status "healthy" (+ response time)
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.integration_status_routes import (
    _normalize_integration_id,
    _ping_provider,
    _token_from_credentials,
    get_current_tenant,
    get_current_user,
    router,
)
from core.database import get_db
from core.models import IntegrationToken, TenantIntegration, UserConnection


class _StubQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._rows)


def _make_db(
    user_connections=(), tenant_integrations=(), integration_tokens=()
):
    rows = {
        UserConnection: list(user_connections),
        TenantIntegration: list(tenant_integrations),
        IntegrationToken: list(integration_tokens),
    }

    class _StubDB:
        def query(self, model):
            return _StubQuery(rows.get(model, []))

    return _StubDB()


def _make_client(db, monkeypatch, env=None, ping=None):
    for name in (
        "GITHUB_TOKEN",
        "GITHUB_ACCESS_TOKEN",
        "SLACK_BOT_TOKEN",
        "SLACK_TOKEN",
        "ZENDESK_API_TOKEN",
        "ZENDESK_ACCESS_TOKEN",
        "OUTLOOK_ACCESS_TOKEN",
        "MICROSOFT_ACCESS_TOKEN",
        "MSGRAPH_ACCESS_TOKEN",
        "GOOGLE_DRIVE_ACCESS_TOKEN",
        "ONEDRIVE_ACCESS_TOKEN",
        "TEAMS_ACCESS_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)

    # Hermetic by default: ambient env creds (this machine exports a live
    # TELEGRAM_BOT_TOKEN) must never produce real provider calls in tests.
    monkeypatch.setattr(
        "api.integration_status_routes._ping_provider",
        ping or _dispatch_ping,
    )

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1")
    app.dependency_overrides[get_current_tenant] = lambda: SimpleNamespace(id="t1")
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


async def _dispatch_ping(provider_id, token):
    """Deterministic stand-in: tokens containing "bad" are rejected."""
    if "bad" in token:
        return False, 12, "HTTP 401"
    return True, 87, None


def _provider(body: dict, provider_id: str) -> dict:
    return body["providers"][provider_id]


def test_id_normalization():
    assert _normalize_integration_id("@activepieces/piece-slack") == "slack"
    assert _normalize_integration_id("GitHub") == "github"


def test_token_from_credentials_prefers_access_token():
    assert (
        _token_from_credentials({"refresh_token": "r", "access_token": "a"})
        == "a"
    )
    assert _token_from_credentials({"anything_key_like": "v"}) == "v"
    assert _token_from_credentials("not-a-dict") is None


@pytest.mark.asyncio
async def test_ping_provider_reports_http_failure(monkeypatch):
    class _FakeResponse:
        status_code = 401

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, *args, **kwargs):
            return _FakeResponse()

    monkeypatch.setattr(
        "api.integration_status_routes.httpx.AsyncClient", _FakeClient
    )
    reachable, elapsed_ms, error = await _ping_provider("github", "bad-token")
    assert reachable is False
    assert error == "HTTP 401"
    assert isinstance(elapsed_ms, int)


def test_env_credential_verified_healthy(monkeypatch):
    client = _make_client(
        _make_db(), monkeypatch, env={"GITHUB_TOKEN": "env-gh-token"}
    )

    github = _provider(client.get("/api/integrations/health-status").json(), "github")
    assert github["connected"] is True
    assert github["source"] == "env"
    assert github["status"] == "healthy"
    assert github["verified"] is True
    assert github["response_time_ms"] == 87


def test_env_credential_unreachable_on_provider_rejection(monkeypatch):
    client = _make_client(
        _make_db(), monkeypatch, env={"GITHUB_TOKEN": "bad-gh-token"}
    )

    github = _provider(client.get("/api/integrations/health-status").json(), "github")
    assert github["status"] == "unreachable"
    assert github["error"] == "HTTP 401"


def test_connected_without_pingable_credential_is_unverified(monkeypatch):
    # Zendesk is connected via env credential but has no one-call ping spec
    # (needs a subdomain): honest "connected", never the stubs' "healthy".
    client = _make_client(
        _make_db(), monkeypatch, env={"ZENDESK_API_TOKEN": "zd-token"}
    )

    zendesk = _provider(client.get("/api/integrations/health-status").json(), "zendesk")
    assert zendesk["connected"] is True
    assert zendesk["source"] == "env"
    assert zendesk["status"] == "connected"
    assert zendesk["verified"] is False


def test_no_connection_means_not_connected(monkeypatch):
    client = _make_client(_make_db(), monkeypatch)

    body = client.get("/api/integrations/health-status").json()
    for provider_id in ("github", "slack", "salesforce", "notion"):
        entry = _provider(body, provider_id)
        assert entry["connected"] is False
        assert entry["status"] == "not_connected"


def test_user_connection_row_drives_status_and_token(monkeypatch):
    connection = SimpleNamespace(
        integration_id="@activepieces/piece-slack",
        credentials={"access_token": "xoxb-stored"},
    )
    client = _make_client(_make_db(user_connections=[connection]), monkeypatch)

    slack = _provider(client.get("/api/integrations/health-status").json(), "slack")
    assert slack["connected"] is True
    assert slack["source"] == "user_connection"
    assert slack["status"] == "healthy"


def test_tenant_integration_without_token_is_unverified(monkeypatch):
    connector = SimpleNamespace(connector_id="notion", integration_id=None)
    client = _make_client(_make_db(tenant_integrations=[connector]), monkeypatch)

    notion = _provider(client.get("/api/integrations/health-status").json(), "notion")
    assert notion["connected"] is True
    assert notion["source"] == "tenant_integration"
    assert notion["status"] == "connected"


def _grant(provider, expires_at, refresh_token=None):
    return SimpleNamespace(
        provider=provider,
        status="active",
        user_id="u1",
        expires_at=expires_at,
        refresh_token=refresh_token,
        access_token="secret-access-value",
    )


def test_connection_status_reports_expired_oauth_authorization_state(monkeypatch):
    now = datetime.now(timezone.utc)
    expired = now - timedelta(hours=1)
    valid = now + timedelta(hours=1)
    client = _make_client(
        _make_db(
            integration_tokens=[
                _grant("microsoft", expired, refresh_token="secret-refresh-value"),
                _grant("github", expired, refresh_token=None),
                _grant("google", valid, refresh_token="secret-refresh-value"),
            ]
        ),
        monkeypatch,
    )

    body = client.get("/api/integrations/connection-status").json()
    providers = body["providers"]

    # Alias fan-out preserves existing mapping and marks every Microsoft card.
    for provider_id in ("outlook", "microsoft365", "onedrive", "teams"):
        entry = providers[provider_id]
        assert entry["connected"] is True
        assert entry["source"] == "oauth_token"
        assert entry["authorization_status"] == "refresh_needed"

    github = providers["github"]
    assert github["connected"] is True
    assert github["source"] == "oauth_token"
    assert github["authorization_status"] == "reconnect_needed"

    # A current grant keeps the existing shape with no authorization_status.
    for provider_id in ("gmail", "gdrive", "google_drive", "google-workspace"):
        entry = providers[provider_id]
        assert entry["connected"] is True
        assert entry["source"] == "oauth_token"
        assert "authorization_status" not in entry

    # Unrelated providers are untouched by the expired Microsoft/GitHub grants.
    assert "authorization_status" not in providers.get("slack", {})
    assert "secret-access-value" not in str(body)
    assert "secret-refresh-value" not in str(body)


def test_oauth_authorization_omitted_for_mixed_or_unknown_expiry(monkeypatch):
    now = datetime.now(timezone.utc)
    expired = now - timedelta(hours=1)
    valid = now + timedelta(hours=1)
    now_naive = now.replace(tzinfo=None)
    client = _make_client(
        _make_db(
            integration_tokens=[
                # One current grant among expired grants => not all expired.
                _grant("microsoft", expired, "refresh"),
                _grant("microsoft", valid),
                # Missing expiry => unknown.
                _grant("github", None),
                # Naive timestamps are interpreted as UTC: past expired,
                # future current.
                _grant("zoho", now_naive - timedelta(minutes=5), "refresh"),
                _grant("slack", now_naive + timedelta(minutes=5), "refresh"),
                # Malformed expiry => unknown.
                _grant("notion", "not-a-timestamp", "refresh"),
            ]
        ),
        monkeypatch,
    )

    providers = client.get("/api/integrations/connection-status").json()["providers"]
    assert "authorization_status" not in providers["outlook"]
    assert "authorization_status" not in providers["github"]
    assert "authorization_status" not in providers["slack"]
    assert "authorization_status" not in providers["notion"]
    # Zoho alias fan-out applies the naive-past expired result consistently.
    assert providers["zoho-crm"]["authorization_status"] == "refresh_needed"
    assert providers["zoho"]["authorization_status"] == "refresh_needed"


def test_oauth_authorization_omitted_for_stronger_selected_source(monkeypatch):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    connection = SimpleNamespace(
        integration_id="outlook",
        status="active",
        user_id="u1",
        credentials={"access_token": "user-connection-token"},
    )
    client = _make_client(
        _make_db(
            user_connections=[connection],
            integration_tokens=[_grant("microsoft", expired, "refresh")],
        ),
        monkeypatch,
    )

    outlook = _provider(
        client.get("/api/integrations/connection-status").json(), "outlook"
    )
    assert outlook["connected"] is True
    assert outlook["source"] == "user_connection"
    assert "authorization_status" not in outlook


def test_expired_oauth_grant_without_refresh_reports_reconnect(monkeypatch):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    client = _make_client(
        _make_db(
            integration_tokens=[_grant("github", expired, refresh_token="   ")]
        ),
        monkeypatch,
    )

    github = _provider(
        client.get("/api/integrations/connection-status").json(), "github"
    )
    assert github["connected"] is True
    assert github["source"] == "oauth_token"
    assert github["authorization_status"] == "reconnect_needed"


def test_catalog_is_complete_and_named(monkeypatch):
    client = _make_client(_make_db(), monkeypatch)

    body = client.get("/api/integrations/health-status").json()
    assert body["providers"]["github"]["name"] == "GitHub"
    assert body["providers"]["gmail"]["name"] == "Gmail"
    assert body["providers"]["zoho-workdrive"]["name"] == "Zoho WorkDrive"
    assert body["checked_at"]


def test_expired_google_grant_with_drive_env_fallback_skips_reconnect(monkeypatch):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    client = _make_client(
        _make_db(
            integration_tokens=[_grant("google", expired, refresh_token=None)]
        ),
        monkeypatch,
        env={"GOOGLE_DRIVE_ACCESS_TOKEN": "env-gdrive-token"},
    )

    body = client.get("/api/integrations/connection-status").json()
    providers = body["providers"]
    for provider_id in ("gdrive", "google_drive"):
        entry = providers[provider_id]
        assert entry["connected"] is True
        assert entry["source"] == "oauth_token"
        assert "authorization_status" not in entry
    assert "env-gdrive-token" not in str(body)
    assert "secret-access-value" not in str(body)


def test_google_drive_env_fallback_health_omits_reconnect_without_leaking(
    monkeypatch,
):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    client = _make_client(
        _make_db(
            integration_tokens=[_grant("google", expired, refresh_token=None)]
        ),
        monkeypatch,
        env={"GOOGLE_DRIVE_ACCESS_TOKEN": "env-gdrive-token"},
    )

    body = client.get("/api/integrations/health-status").json()
    for provider_id in ("gdrive", "google_drive"):
        entry = _provider(body, provider_id)
        assert entry["connected"] is True
        assert entry["source"] == "oauth_token"
        assert entry["status"] == "healthy"
        assert "authorization_status" not in entry
    assert "env-gdrive-token" not in str(body)
    assert "secret-access-value" not in str(body)


def test_blank_google_drive_env_token_keeps_reconnect_warning(monkeypatch):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    client = _make_client(
        _make_db(
            integration_tokens=[_grant("google", expired, refresh_token=None)]
        ),
        monkeypatch,
        env={"GOOGLE_DRIVE_ACCESS_TOKEN": "   "},
    )

    providers = client.get("/api/integrations/connection-status").json()["providers"]
    for provider_id in ("gdrive", "google_drive"):
        assert providers[provider_id]["authorization_status"] == "reconnect_needed"


def test_expired_google_grant_without_env_fallback_still_reconnects(monkeypatch):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    client = _make_client(
        _make_db(
            integration_tokens=[_grant("google", expired, refresh_token=None)]
        ),
        monkeypatch,
    )

    providers = client.get("/api/integrations/connection-status").json()["providers"]
    for provider_id in ("gdrive", "google_drive"):
        assert providers[provider_id]["authorization_status"] == "reconnect_needed"


def test_google_drive_env_fallback_preserves_refresh_needed_hint(monkeypatch):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    client = _make_client(
        _make_db(
            integration_tokens=[_grant("google", expired, refresh_token="refresh")]
        ),
        monkeypatch,
        env={"GOOGLE_DRIVE_ACCESS_TOKEN": "env-gdrive-token"},
    )

    providers = client.get("/api/integrations/connection-status").json()["providers"]
    for provider_id in ("gdrive", "google_drive"):
        assert providers[provider_id]["authorization_status"] == "refresh_needed"


def test_env_fallback_is_not_generalized_to_other_providers(monkeypatch):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    client = _make_client(
        _make_db(
            integration_tokens=[
                _grant("microsoft", expired, refresh_token=None),
                _grant("github", expired, refresh_token=None),
            ]
        ),
        monkeypatch,
        env={
            "ONEDRIVE_ACCESS_TOKEN": "env-onedrive-token",
            "OUTLOOK_ACCESS_TOKEN": "env-outlook-token",
            "TEAMS_ACCESS_TOKEN": "env-teams-token",
            "GITHUB_ACCESS_TOKEN": "env-github-token",
        },
    )

    providers = client.get("/api/integrations/connection-status").json()["providers"]
    for provider_id in (
        "microsoft365",
        "outlook",
        "onedrive",
        "teams",
        "github",
    ):
        assert providers[provider_id]["authorization_status"] == "reconnect_needed"


def test_connection_status_env_fallback_check_never_probes(monkeypatch):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    probes = []

    def _forbidden_ping(provider_id, token):
        probes.append(provider_id)
        raise AssertionError("connection-status must not probe providers")

    client = _make_client(
        _make_db(
            integration_tokens=[_grant("google", expired, refresh_token=None)]
        ),
        monkeypatch,
        env={"GOOGLE_DRIVE_ACCESS_TOKEN": "env-gdrive-token"},
        ping=_forbidden_ping,
    )

    body = client.get("/api/integrations/connection-status").json()
    assert probes == []
    assert body["providers"]["gdrive"]["connected"] is True
    assert "env-gdrive-token" not in str(body)
