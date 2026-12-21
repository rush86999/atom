import asyncio
import inspect
import logging
import os
from typing import Dict, List, Optional
from playwright.async_api import Browser, BrowserContext, Page, async_playwright

logger = logging.getLogger(__name__)

class BrowserManager:
    """
    Manages Playwright browser instances and contexts.
    Abstraction layer to support future "Remote Cloud PC" connections.
    """
    _instance = None

    def __init__(self, headless: bool = True):
        self.headless = headless
        self.playwright = None
        self.browser: Optional[Browser] = None
        self.active_contexts: List[BrowserContext] = []
        self._lifecycle_lock = asyncio.Lock()

    @classmethod
    def get_instance(cls, headless: bool = True):
        if cls._instance is None:
            cls._instance = BrowserManager(headless)
        return cls._instance

    async def _browser_is_connected(self) -> bool:
        """Check the cached handle without issuing any CDP commands."""
        browser = self.browser
        if browser is None:
            return False

        try:
            connected = browser.is_connected()
            if inspect.isawaitable(connected):
                connected = await connected
        except Exception:
            return False

        return bool(connected)

    async def _ensure_browser(self):
        """Ensure a usable browser exists. Caller must hold the lifecycle lock."""
        if await self._browser_is_connected():
            return

        # The cached browser is missing, closed, or disconnected. Drop the
        # stale handle and its dead contexts without touching the dead connection.
        self.browser = None
        self.active_contexts.clear()

        logger.info("Starting Browser Engine...")
        cdp_url = os.getenv("BROWSER_WS_ENDPOINT")

        created_playwright = False
        if self.playwright is None:
            self.playwright = await async_playwright().start()
            created_playwright = True

        try:
            if cdp_url:
                logger.info(f"Connecting to remote browser at {cdp_url}...")
                self.browser = await self.playwright.chromium.connect_over_cdp(cdp_url)
                logger.info("Connected to remote browser.")
            else:
                # User Agent & Viewport to mimic Desktop
                self.browser = await self.playwright.chromium.launch(
                    headless=self.headless,
                    args=['--no-sandbox', '--disable-setuid-sandbox', '--disable-gpu', '--disable-dev-shm-usage', '--single-process']
                )
                logger.info("Browser Engine started (Local).")
        except Exception:
            self.browser = None
            if created_playwright and self.playwright is not None:
                try:
                    await self.playwright.stop()
                except Exception:
                    logger.debug("Failed to stop Playwright after startup failure.", exc_info=True)
                self.playwright = None
            raise

    async def start(self):
        """Initialize Playwright and Browser."""
        async with self._lifecycle_lock:
            await self._ensure_browser()

    async def new_context(self) -> BrowserContext:
        """Create a new isolated browser context."""
        async with self._lifecycle_lock:
            await self._ensure_browser()

            try:
                context = await self.browser.new_context(
                    viewport={'width': 1280, 'height': 720},
                    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    accept_downloads=True
                )
            except Exception:
                # Do not retry context creation, but forget a handle that has
                # become stale so a later task can reconnect cleanly.
                if not await self._browser_is_connected():
                    self.browser = None
                    self.active_contexts.clear()
                raise

            self.active_contexts.append(context)
            return context

    async def close(self):
        """Shutdown all contexts and browser."""
        async with self._lifecycle_lock:
            contexts = list(self.active_contexts)
            self.active_contexts.clear()
            for ctx in contexts:
                try:
                    await ctx.close()
                except Exception:
                    logger.debug("Failed to close browser context during shutdown.", exc_info=True)

            browser = self.browser
            self.browser = None
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    logger.debug("Failed to close browser during shutdown.", exc_info=True)

            playwright = self.playwright
            self.playwright = None
            if playwright is not None:
                try:
                    await playwright.stop()
                except Exception:
                    logger.debug("Failed to stop Playwright during shutdown.", exc_info=True)

            logger.info("Browser Engine stopped.")
