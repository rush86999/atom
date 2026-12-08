"""Check saved mini-app state through the ordinary, authenticated Canvas UI."""

import json
import re
from urllib.parse import urlparse

from playwright.sync_api import expect


def assert_saved_state(page, frontend_origin, canvas_id, expected_state):
    # Register before expanding so a fast response cannot be missed.
    page.goto(f"{frontend_origin}/canvas/{canvas_id}", wait_until="domcontentloaded")
    panel = page.get_by_text("Mini-App Harness", exact=True)
    expect(panel).to_be_visible(timeout=90_000)

    def is_state_read(response):
        request = response.request
        if request.method != "POST" or urlparse(response.url).path != "/api/rpc/mini_app_get_state":
            return False
        try:
            body = request.post_data_json
        except (ValueError, TypeError):
            return False
        return isinstance(body, dict) and body.get("params") == {"canvas_id": canvas_id}

    with page.expect_response(is_state_read, timeout=30_000) as pending:
        panel.click()
    response = pending.value
    assert response.ok, response.status
    envelope = response.json()
    assert envelope["success"] is True
    result = envelope["data"]
    assert result["canvas_id"] == canvas_id
    assert result["state"] == expected_state
    expect(page.get_by_text(
        f'Live instance state (v{result["version"]})', exact=True
    )).to_be_visible()
    for key, value in expected_state.items():
        entry = re.escape(json.dumps(key)) + r":\s*" + re.escape(json.dumps(value))
        expect(page.locator("pre").filter(has_text=re.compile(entry))).to_be_visible()
    return result["version"]


def verify_as_owner(frontend_origin, email, password, canvas_id, expected_state, screenshot=None):
    """Use a fresh browser context so the read cannot depend on cached UI state."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(service_workers="block", viewport={"width": 1440, "height": 1000})
        try:
            page = context.new_page()
            page.goto(f"{frontend_origin}/login", wait_until="domcontentloaded", timeout=90_000)
            page.get_by_test_id("login-email-input").fill(email)
            page.get_by_test_id("login-password-input").fill(password)
            page.get_by_test_id("login-submit-button").click()
            page.wait_for_url(f"{frontend_origin}/dashboard", timeout=60_000)
            page.wait_for_function("Boolean(localStorage.getItem('auth_token'))")
            version = assert_saved_state(page, frontend_origin, canvas_id, expected_state)
            if screenshot is not None:
                page.screenshot(path=str(screenshot))
            return version
        finally:
            context.close()
            browser.close()


def verify_restarted_instance(backend_origin, email, password, canvas_id, expected_state, output_dir):
    """Start a fresh Next.js process pointed only at the restarted scratch API."""
    import os
    from pathlib import Path
    import secrets
    import signal
    import subprocess

    source = Path(__file__).resolve().parents[2] / "frontend-nextjs"
    frontend = output_dir / "frontend"
    subprocess.run(
        ["rsync", "-a", "--exclude=node_modules", "--exclude=.next*", "--exclude=.env*",
         f"{source}/", str(frontend)],
        check=True,
    )
    (frontend / "node_modules").symlink_to(source / "node_modules", target_is_directory=True)
    port = 18380
    frontend_origin = f"http://127.0.0.1:{port}"
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "NEXT_PUBLIC_API_URL": backend_origin,
        "BACKEND_URL": backend_origin,
        "NEXTAUTH_URL": frontend_origin,
        "NEXTAUTH_SECRET": secrets.token_urlsafe(48),
        "NEXT_PUBLIC_ALLOW_LOOPBACK": "1",
        "NEXT_TELEMETRY_DISABLED": "1",
    }
    with (output_dir / "next-browser.log").open("w") as log:
        server = subprocess.Popen(
            ["node", "node_modules/next/dist/bin/next", "dev", "--webpack", "--hostname", "127.0.0.1", "--port", str(port)],
            cwd=frontend,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            import urllib.error
            import urllib.request
            import time

            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError("Next.js exited before browser startup")
                try:
                    with urllib.request.urlopen(f"{frontend_origin}/favicon.ico", timeout=2):
                        break
                except urllib.error.HTTPError:
                    break  # The HTTP listener is available.
                except OSError:
                    time.sleep(0.5)
            else:
                raise TimeoutError("Next.js did not listen within 60 seconds")
            return verify_as_owner(
                frontend_origin, email, password, canvas_id, expected_state,
                output_dir / "canvas-saved-instance.png",
            )
        finally:
            if server.poll() is None:
                os.killpg(server.pid, signal.SIGTERM)
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(server.pid, signal.SIGKILL)
                    server.wait(timeout=10)
