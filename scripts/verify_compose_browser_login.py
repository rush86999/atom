"""Verify browser sign-in after the Compose containers have been recreated."""

import os
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def main() -> None:
    frontend, backend, email, account_id = sys.argv[1:]
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page()
        auth_paths = {"/api/auth/login", "/api/auth/csrf", "/api/auth/session",
                      "/api/auth/callback/credentials"}
        auth_responses = []

        def record_auth_response(response) -> None:
            path = urlsplit(response.url).path
            if path in auth_paths:
                auth_responses.append(f"{response.request.method} {path} {response.status}")

        page.on("response", record_auth_response)
        page.goto(f"{frontend}/login", wait_until="domcontentloaded")
        page.get_by_test_id("login-email-input").fill(email)
        page.get_by_test_id("login-password-input").fill(os.environ["COMPOSE_TEST_PASSWORD"])
        page.get_by_test_id("login-submit-button").click()
        try:
            expect(page.get_by_test_id("login-email-input")).not_to_be_visible(timeout=30_000)
        except AssertionError:
            diagnostic = ", ".join(auth_responses) or "no auth responses"
            raise AssertionError(f"Browser stayed on login. Auth responses: {diagnostic}") from None
        session = page.request.get(f"{frontend}/api/auth/session")
        assert session.ok, f"Web session returned HTTP {session.status}"
        assert session.json().get("user", {}).get("email") == email, "Web session identity mismatch"
        token = page.evaluate("localStorage.getItem('auth_token')")
        assert token, "Login did not store a backend token"
        identity = page.request.get(f"{backend}/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert identity.ok, f"Backend identity returned HTTP {identity.status}"
        user = identity.json()
        assert user.get("id") == account_id and user.get("email") == email, "Retained account mismatch"
    print("Browser sign-in verified against the retained Compose account")


if __name__ == "__main__":
    main()
