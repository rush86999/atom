import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.append(os.getcwd())

from browser_engine.driver import BrowserManager


class TestPhase26Remote(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        BrowserManager._instance = None

    def tearDown(self):
        BrowserManager._instance = None

    async def test_remote_connection_logic(self):
        print("\n--- Phase 26: Remote Browser Connection Test ---")

        # Reset Singleton
        BrowserManager._instance = None

        # Mock Playwright
        mock_playwright = AsyncMock()
        mock_browser = AsyncMock()
        mock_playwright.chromium.connect_over_cdp.return_value = mock_browser

        # Patch async_playwright to return our mock
        with patch('browser_engine.driver.async_playwright', return_value=MagicMock(start=AsyncMock(return_value=mock_playwright))):

            # Patch Environment Variable
            with patch.dict(os.environ, {"BROWSER_WS_ENDPOINT": "ws://remote-browser:3000"}):

                # Initialize Manager
                manager = BrowserManager.get_instance()
                await manager.start()

                # Check if connect_over_cdp was called
                mock_playwright.chromium.connect_over_cdp.assert_called_with("ws://remote-browser:3000")
                print("✅ connect_over_cdp called with correct endpoint")

                # Check if launch was NOT called
                mock_playwright.chromium.launch.assert_not_called()
                print("✅ standard launch() was skipped")

    async def test_close_clears_handles_and_allows_reuse(self):
        first_browser = AsyncMock()
        first_browser.is_connected.return_value = True
        first_context = AsyncMock()
        first_browser.new_context.return_value = first_context

        second_browser = AsyncMock()
        second_browser.is_connected.return_value = True
        second_context = AsyncMock()
        second_browser.new_context.return_value = second_context

        first_playwright = AsyncMock()
        first_playwright.chromium.connect_over_cdp.return_value = first_browser
        second_playwright = AsyncMock()
        second_playwright.chromium.connect_over_cdp.return_value = second_browser

        start_playwright = AsyncMock(side_effect=[first_playwright, second_playwright])
        factory = MagicMock(start=start_playwright)

        with patch('browser_engine.driver.async_playwright', return_value=factory):
            with patch.dict(os.environ, {"BROWSER_WS_ENDPOINT": "ws://remote-browser:3000"}):
                manager = BrowserManager.get_instance()
                await manager.start()
                context = await manager.new_context()
                self.assertIs(context, first_context)

                await manager.close()

                first_context.close.assert_awaited_once()
                first_browser.close.assert_awaited_once()
                first_playwright.stop.assert_awaited_once()
                self.assertIsNone(manager.browser)
                self.assertIsNone(manager.playwright)
                self.assertEqual(manager.active_contexts, [])

                replacement = await manager.new_context()

                self.assertIs(replacement, second_context)
                self.assertEqual(start_playwright.await_count, 2)
                self.assertEqual(first_playwright.chromium.connect_over_cdp.await_count, 1)
                self.assertEqual(second_playwright.chromium.connect_over_cdp.await_count, 1)
                second_browser.new_context.assert_awaited_once()
                self.assertIs(manager.browser, second_browser)
                self.assertEqual(manager.active_contexts, [second_context])

    async def test_disconnected_browser_is_replaced_without_restarting_playwright(self):
        old_browser = AsyncMock()
        old_browser.is_connected.return_value = True
        old_context = AsyncMock()
        old_browser.new_context.return_value = old_context

        new_browser = AsyncMock()
        new_browser.is_connected.return_value = True
        new_context_result = AsyncMock()
        new_browser.new_context.return_value = new_context_result

        mock_playwright = AsyncMock()
        mock_playwright.chromium.connect_over_cdp.side_effect = [old_browser, new_browser]
        start_playwright = AsyncMock(return_value=mock_playwright)
        factory = MagicMock(start=start_playwright)

        with patch('browser_engine.driver.async_playwright', return_value=factory):
            with patch.dict(os.environ, {"BROWSER_WS_ENDPOINT": "ws://remote-browser:3000"}):
                manager = BrowserManager.get_instance()
                await manager.start()
                stale_context = await manager.new_context()
                self.assertIs(stale_context, old_context)

                old_browser.is_connected.return_value = False

                replacement = await manager.new_context()

                self.assertIs(replacement, new_context_result)
                self.assertIs(manager.browser, new_browser)
                self.assertEqual(manager.active_contexts, [new_context_result])
                self.assertEqual(mock_playwright.chromium.connect_over_cdp.await_count, 2)
                start_playwright.assert_awaited_once()
                mock_playwright.stop.assert_not_awaited()
                old_browser.new_context.assert_awaited_once()
                old_context.close.assert_not_awaited()
                old_browser.close.assert_not_awaited()
                new_browser.new_context.assert_awaited_once_with(
                    viewport={'width': 1280, 'height': 720},
                    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    accept_downloads=True
                )

    async def test_simultaneous_new_contexts_reconnect_once(self):
        old_browser = AsyncMock()
        old_browser.is_connected.return_value = False

        fresh_context_a = AsyncMock()
        fresh_context_b = AsyncMock()
        fresh_browser = AsyncMock()
        fresh_browser.is_connected.return_value = True
        fresh_browser.new_context.side_effect = [fresh_context_a, fresh_context_b]

        mock_playwright = AsyncMock()

        async def connect_over_cdp(endpoint):
            await asyncio.sleep(0)
            return fresh_browser

        mock_playwright.chromium.connect_over_cdp.side_effect = connect_over_cdp

        manager = BrowserManager()
        manager.playwright = mock_playwright
        manager.browser = old_browser

        with patch('browser_engine.driver.async_playwright') as playwright_factory:
            with patch.dict(os.environ, {"BROWSER_WS_ENDPOINT": "ws://remote-browser:3000"}):
                first, second = await asyncio.gather(
                    manager.new_context(),
                    manager.new_context(),
                )

        self.assertCountEqual([first, second], [fresh_context_a, fresh_context_b])
        self.assertCountEqual(manager.active_contexts, [fresh_context_a, fresh_context_b])
        self.assertIs(manager.browser, fresh_browser)
        mock_playwright.chromium.connect_over_cdp.assert_awaited_once_with("ws://remote-browser:3000")
        playwright_factory.assert_not_called()
        old_browser.close.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
