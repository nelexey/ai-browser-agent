"""
Browser controller using Playwright with persistent session support.
"""
import asyncio
import base64
from pathlib import Path
from playwright.async_api import async_playwright, Browser, BrowserContext, Page


class BrowserController:
    def __init__(self, user_data_dir: str = None):
        self.user_data_dir = user_data_dir or str(Path.home() / ".browser-agent" / "profile")
        self.playwright = None
        self.browser: Browser = None
        self.context: BrowserContext = None
        self.page: Page = None
        self._lock = asyncio.Lock()
        # DOM cache - cleared on navigation/click
        self._dom_cache = None
        self._dom_cache_url = None

    async def start(self):
        """Start browser with persistent profile."""
        Path(self.user_data_dir).mkdir(parents=True, exist_ok=True)

        self.playwright = await async_playwright().start()

        # Launch persistent context (keeps cookies, logins, etc.)
        self.context = await self.playwright.firefox.launch_persistent_context(
            self.user_data_dir,
            headless=False,
            viewport={"width": 1280, "height": 900},
        )

        # Get or create page
        if self.context.pages:
            self.page = self.context.pages[0]
        else:
            self.page = await self.context.new_page()

        return self

    async def stop(self):
        """Close browser."""
        if self.context:
            await self.context.close()
        if self.playwright:
            await self.playwright.stop()

    async def navigate(self, url: str) -> dict:
        """Navigate to URL."""
        self._invalidate_dom_cache()
        async with self._lock:
            try:
                await self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
                # networkidle is best-effort — SPA sites often never fully idle
                try:
                    await self.page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass
                return {
                    "success": True,
                    "url": self.page.url,
                    "title": await self.page.title()
                }
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def screenshot(self, full_page: bool = False) -> str:
        """Take screenshot, return base64 JPEG (compressed for efficiency)."""
        async with self._lock:
            data = await self.page.screenshot(
                full_page=full_page,
                type="jpeg",
                quality=70  # Good balance of quality vs size
            )
            return base64.b64encode(data).decode()

    def _invalidate_dom_cache(self):
        """Clear DOM cache (call after navigation or clicks)."""
        self._dom_cache = None
        self._dom_cache_url = None

    async def get_page_content(self, use_cache: bool = True) -> dict:
        """Get simplified page content for AI analysis. Cached until page changes."""
        async with self._lock:
            current_url = self.page.url
            if use_cache and self._dom_cache and self._dom_cache_url == current_url:
                return self._dom_cache
            # Extract interactive elements with their text and attributes
            content = await self.page.evaluate("""() => {
                const getSelector = (el) => {
                    if (el.id) return '#' + el.id;
                    if (el.getAttribute('data-testid')) return `[data-testid="${el.getAttribute('data-testid')}"]`;
                    if (el.getAttribute('name')) return `[name="${el.getAttribute('name')}"]`;
                    if (el.className && typeof el.className === 'string') {
                        const classes = el.className.trim().split(/\\s+/).slice(0, 2).join('.');
                        if (classes) return el.tagName.toLowerCase() + '.' + classes;
                    }
                    return el.tagName.toLowerCase();
                };

                const getElementInfo = (el) => {
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) return null;

                    const text = (el.innerText || el.value || el.placeholder || el.alt || el.title || '').slice(0, 100).trim();
                    const type = el.getAttribute('type') || '';
                    const href = el.getAttribute('href') || '';

                    return {
                        tag: el.tagName.toLowerCase(),
                        selector: getSelector(el),
                        text: text,
                        type: type,
                        href: href.slice(0, 200),
                        role: el.getAttribute('role') || '',
                        ariaLabel: el.getAttribute('aria-label') || '',
                        placeholder: el.getAttribute('placeholder') || ''
                    };
                };

                const elements = [];
                const seen = new Set();

                // Interactive elements
                const selectors = [
                    'a[href]', 'button', 'input', 'textarea', 'select',
                    '[role="button"]', '[role="link"]', '[role="menuitem"]',
                    '[onclick]', '[data-testid]'
                ];

                for (const selector of selectors) {
                    for (const el of document.querySelectorAll(selector)) {
                        const info = getElementInfo(el);
                        if (info && !seen.has(info.selector)) {
                            seen.add(info.selector);
                            elements.push(info);
                        }
                    }
                }

                // Get page structure
                const headings = Array.from(document.querySelectorAll('h1, h2, h3')).map(h => ({
                    level: h.tagName,
                    text: h.innerText.slice(0, 100)
                }));

                // Get visible text content (limited)
                const mainText = (document.body.innerText || '').slice(0, 3000);

                return {
                    url: window.location.href,
                    title: document.title,
                    headings: headings.slice(0, 20),
                    elements: elements.slice(0, 100),
                    textPreview: mainText
                };
            }""")

            # Cache the result
            self._dom_cache = content
            self._dom_cache_url = current_url
            return content

    async def click(self, selector: str) -> dict:
        """Click element by selector with auto scroll-into-view and popup handling."""
        self._invalidate_dom_cache()
        async with self._lock:
            try:
                # Dismiss any blocking popups/dialogs first
                await self._dismiss_popups()

                # Scroll element into view before clicking
                await self.page.evaluate(
                    "selector => { const el = document.querySelector(selector); if (el) el.scrollIntoView({block:'center', behavior:'instant'}); }",
                    selector
                )
                await asyncio.sleep(0.2)

                await self.page.click(selector, timeout=5000)
                # Wait for potential page change after click
                try:
                    await self.page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass  # timeout is fine — page may not navigate
                return {"success": True, "selector": selector}
            except Exception as e:
                return {"success": False, "error": str(e), "selector": selector}

    async def _dismiss_popups(self):
        """Try to dismiss common popups/cookies banners."""
        close_selectors = [
            '[class*="cookie"] button[class*="close"], [class*="cookie"] button[class*="accept"]',
            '.modal [class*="close"], [class*="modal"] [class*="close"]',
            '[class*="popup"] [class*="close"]',
            'button[aria-label="Закрыть"], button[aria-label="Close"]',
        ]
        for sel in close_selectors:
            try:
                el = await self.page.query_selector(sel)
                if el:
                    await el.click(timeout=1000)
                    await asyncio.sleep(0.3)
                    break
            except Exception:
                continue

    async def type_text(self, selector: str, text: str, clear: bool = True) -> dict:
        """Type text into element."""
        async with self._lock:
            try:
                if clear:
                    await self.page.fill(selector, text, timeout=5000)
                else:
                    await self.page.type(selector, text, timeout=5000)
                return {"success": True, "selector": selector, "text": text}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def press_key(self, key: str) -> dict:
        """Press keyboard key (Enter, Tab, Escape, etc.)."""
        async with self._lock:
            try:
                await self.page.keyboard.press(key)
                return {"success": True, "key": key}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def scroll(self, direction: str = "down", amount: int = 500) -> dict:
        """Scroll page."""
        async with self._lock:
            try:
                delta = amount if direction == "down" else -amount
                await self.page.mouse.wheel(0, delta)
                await asyncio.sleep(0.3)
                return {"success": True, "direction": direction, "amount": amount}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def go_back(self) -> dict:
        """Go back in history."""
        async with self._lock:
            try:
                await self.page.go_back(timeout=10000)
                return {"success": True, "url": self.page.url}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def wait(self, seconds: float) -> dict:
        """Wait for specified time."""
        await asyncio.sleep(seconds)
        return {"success": True, "waited": seconds}

    async def get_info(self) -> dict:
        """Get current page info."""
        return {
            "url": self.page.url,
            "title": await self.page.title()
        }

    async def click_at(self, x: int, y: int) -> dict:
        """Click at specific screen coordinates."""
        self._invalidate_dom_cache()
        async with self._lock:
            try:
                await self._dismiss_popups()
                await self.page.mouse.click(x, y)
                try:
                    await self.page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass
                return {"success": True, "x": x, "y": y}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def click_by_text(self, text: str, tag: str = None, exact: bool = False) -> dict:
        """Click element by its visible text content."""
        self._invalidate_dom_cache()
        async with self._lock:
            try:
                await self._dismiss_popups()

                # Build locator based on text
                if exact:
                    locator = self.page.get_by_text(text, exact=True)
                else:
                    locator = self.page.get_by_text(text)

                # Optionally filter by tag
                if tag:
                    locator = self.page.locator(tag).filter(has_text=text)

                # Check how many elements match
                count = await locator.count()
                if count == 0:
                    return {"success": False, "error": f"No element found with text '{text}'"}

                # Click the first visible one
                await locator.first.scroll_into_view_if_needed()
                await asyncio.sleep(0.2)
                await locator.first.click(timeout=5000)

                try:
                    await self.page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass

                return {"success": True, "text": text, "matches_found": count}
            except Exception as e:
                return {"success": False, "error": str(e)}
