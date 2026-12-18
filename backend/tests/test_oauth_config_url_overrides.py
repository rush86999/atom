"""OAuthConfig journey/e2e URL overrides.

The generic OAuth flow (api/oauth_routes.py) is provider-agnostic; only the
provider's authorize/token endpoints differ. Journey tests point those at a
local mock via {PREFIX}_AUTHORIZE_URL / {PREFIX}_TOKEN_URL, derived from each
config's client-id env name — the same pattern as MICROSOFT_AUTHORITY_BASE
and ZOHO_ACCOUNTS_BASE. These tests lock the derivation so a renamed env
var cannot silently strand a provider on its real domain.
"""

import importlib
import os
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest

import core.oauth_handler as oauth_handler_module
from core.oauth_handler import (
    MICROSOFT_OAUTH_CONFIG,
    PROVIDER_CONFIGS,
    OAuthConfig,
)


def _config_for(client_id_env: str) -> OAuthConfig:
    return OAuthConfig(
        client_id_env=client_id_env,
        client_secret_env="X_CLIENT_SECRET",
        redirect_uri_env="X_REDIRECT_URI",
        auth_url="https://real.example.com/authorize",
        token_url="https://real.example.com/token",
        scopes=["scope"],
    )


def test_override_derived_from_client_id_env():
    with patch.dict(
        os.environ,
        {
            "GOOGLE_AUTHORIZE_URL": "http://127.0.0.1:9/google/authorize",
            "GOOGLE_TOKEN_URL": "http://127.0.0.1:9/google/token",
        },
    ):
        config = _config_for("GOOGLE_CLIENT_ID")
    assert config.auth_url == "http://127.0.0.1:9/google/authorize"
    assert config.token_url == "http://127.0.0.1:9/google/token"


def test_no_override_keeps_real_endpoints():
    config = _config_for("SLACK_CLIENT_ID")
    assert config.auth_url == "https://real.example.com/authorize"
    assert config.token_url == "https://real.example.com/token"


def test_every_provider_config_resolves_a_unique_prefix():
    """Each catalog config must derive a distinct override prefix — two
    providers collapsing onto one prefix would let a single env var move
    both providers' endpoints."""
    def prefix_of(client_id_env: str) -> str:
        if client_id_env.endswith("_CLIENT_ID"):
            return client_id_env[: -len("_CLIENT_ID")]
        if client_id_env.endswith("_API_KEY"):
            return client_id_env[: -len("_API_KEY")]
        return client_id_env

    prefixes = [prefix_of(c._client_id_env) for c in PROVIDER_CONFIGS.values()]
    assert len(prefixes) == len(set(prefixes)), (
        f"override prefixes collide: {sorted(prefixes)}"
    )
    # Trello's client-id env is TRELLO_API_KEY — its override prefix must
    # still be the plain provider name.
    assert prefix_of("TRELLO_API_KEY") == "TRELLO"
    # Microsoft keeps its dedicated authority override too.
    assert "login.microsoftonline.com" in MICROSOFT_OAUTH_CONFIG.auth_url


_MICROSOFT_ENV_KEYS = (
    "MICROSOFT_CLIENT_ID",
    "MICROSOFT_CLIENT_SECRET",
    "MICROSOFT_REDIRECT_URI",
    "MICROSOFT_OAUTH_SCOPES",
    "MICROSOFT_AUTHORIZE_URL",
    "MICROSOFT_TOKEN_URL",
    "MICROSOFT_AUTHORITY_BASE",
    "MICROSOFT_TENANT_ID",
)
_SYNTHETIC_MICROSOFT_ENV = {
    "MICROSOFT_CLIENT_ID": "synthetic-ms-client-id",
    "MICROSOFT_CLIENT_SECRET": "synthetic-ms-client-secret",
    "MICROSOFT_REDIRECT_URI": "https://synthetic.example.test/oauth/microsoft/callback",
}
_LEGACY_MICROSOFT_DEFAULT_SCOPES = [
    "https://graph.microsoft.com/Calendars.ReadWrite",
    "https://graph.microsoft.com/Mail.ReadWrite",
    "https://graph.microsoft.com/Mail.Send",
    "https://graph.microsoft.com/Files.ReadWrite",
    "https://graph.microsoft.com/Contacts.Read",
    "https://graph.microsoft.com/User.Read",
    "offline_access",
]


@contextmanager
def _reload_real_handler_with_microsoft_env(env_overrides):
    """Reload the real handler module under a synthetic Microsoft env.

    MICROSOFT_OAUTH_CONFIG snapshots its scope env at import time, like the
    other provider configs, so tests reload the real module rather than
    constructing a stand-in config. Restore the original env and module on
    exit, including when the reload itself rejects invalid configuration.
    """
    saved_env = {key: os.environ.get(key) for key in _MICROSOFT_ENV_KEYS}
    try:
        for key in _MICROSOFT_ENV_KEYS:
            os.environ.pop(key, None)
        os.environ.update(env_overrides)
        module = importlib.reload(oauth_handler_module)
        yield module
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        importlib.reload(oauth_handler_module)


def _microsoft_authorize_params(module):
    handler = module.OAuthHandler(module.MICROSOFT_OAUTH_CONFIG)
    url = handler.get_authorization_url(state="synthetic-state")
    parsed = urlparse(url)
    assert parsed.scheme == "https"
    assert parsed.netloc == "login.microsoftonline.com"
    assert parsed.path == "/common/oauth2/v2.0/authorize"
    params = parse_qs(parsed.query)
    assert params["client_id"] == ["synthetic-ms-client-id"]
    assert params["redirect_uri"] == [
        "https://synthetic.example.test/oauth/microsoft/callback"
    ]
    assert params["response_type"] == ["code"]
    assert params["state"] == ["synthetic-state"]
    return params


@pytest.mark.parametrize(
    ("raw_scopes", "expected_scope"),
    [
        ("Mail.Read User.Read", "Mail.Read User.Read"),
        ("User.Read, Mail.Read", "User.Read Mail.Read"),
        ("Mail.Read,User.Read offline_access", "Mail.Read User.Read offline_access"),
    ],
)
def test_microsoft_scopes_env_override_builds_ordered_authorize_url(
    raw_scopes, expected_scope
):
    env = {**_SYNTHETIC_MICROSOFT_ENV, "MICROSOFT_OAUTH_SCOPES": raw_scopes}
    with _reload_real_handler_with_microsoft_env(env) as module:
        params = _microsoft_authorize_params(module)

    assert params["scope"] == [expected_scope]
    assert "https://graph.microsoft.com/Mail.ReadWrite" not in params["scope"][0]
    assert "https://graph.microsoft.com/Calendars.ReadWrite" not in params["scope"][0]


def test_microsoft_scopes_env_absent_keeps_legacy_default_authorize_url():
    with _reload_real_handler_with_microsoft_env(
        _SYNTHETIC_MICROSOFT_ENV
    ) as module:
        params = _microsoft_authorize_params(module)

    assert params["scope"] == [" ".join(_LEGACY_MICROSOFT_DEFAULT_SCOPES)]


@pytest.mark.parametrize("blank_scopes", ["", "   ", ", ,", "\t\n"])
def test_microsoft_scopes_env_blank_is_rejected_without_broad_defaults(
    blank_scopes
):
    env = {**_SYNTHETIC_MICROSOFT_ENV, "MICROSOFT_OAUTH_SCOPES": blank_scopes}
    with pytest.raises(ValueError, match="MICROSOFT_OAUTH_SCOPES"):
        with _reload_real_handler_with_microsoft_env(env):
            pass
