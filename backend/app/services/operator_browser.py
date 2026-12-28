"""Harvey's own Chrome window, driven with Playwright.

It uses the Chrome already installed on this PC with a separate profile in
data/harvey-browser, so the owner's everyday Chrome, accounts and passwords
stay apart. The owner signs in to sites there once if a task needs it.
Playwright's sync API is single-threaded: only the Operator worker thread
may call this class.
"""

import urllib.parse
from pathlib import Path

PROFILE = Path(__file__).resolve().parents[3] / "data" / "harvey-browser"
MAX_TEXT = 12000
JOB_PAGE_CHECKS = ("just a moment", "verify you are human", "checking your browser", "challenge - upwork",
                   "enable javascript and cookies", "security check")


NO_PROGRAMS = ("linkedin.com", "facebook.com", "instagram.com", "upwork.com")      # their rules do not allow a program to browse them


def _allowed(url):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if any(host == s or host.endswith("." + s) for s in NO_PROGRAMS):
        raise BrowserError(f"{host} does not allow programs to browse it. Open it yourself in your own Chrome.")


class BrowserError(ValueError):
    pass


class HarveyBrowser:
    def __init__(self):
        self._playwright = None
        self._context = None

    # The page is opened lazily so tasks that never browse do not start Chrome.
    def _page(self):
        if self._context is None:
            from playwright.sync_api import sync_playwright
            PROFILE.mkdir(parents=True, exist_ok=True)
            self._playwright = sync_playwright().start()
            launched = None
            for channel in ("chrome", "msedge"):
                try:
                    launched = self._playwright.chromium.launch_persistent_context(
                        str(PROFILE), channel=channel, headless=False, no_viewport=True,
                        # Look like a normal Chrome window so sites (e.g. Google sign-in) accept the owner's login.
                        args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
                        ignore_default_args=["--enable-automation"], accept_downloads=False)
                    break
                except Exception as error:
                    reason = str(error)
                    continue
            if launched is None:
                self.close()
                if "ProcessSingleton" in locals().get("reason", "") or "user data directory is already in use" in locals().get("reason", ""):
                    raise BrowserError("Harvey's Chrome profile is open in another window. Close that window and try again.")
                raise BrowserError("Chrome or Edge could not be started for Harvey.")
            self._context = launched
        pages = [p for p in self._context.pages if not p.is_closed()]
        page = pages[-1] if pages else self._context.new_page()
        page.bring_to_front()
        return page

    def close(self):
        try:
            if self._context:
                self._context.close()
        except Exception:
            pass
        try:
            if self._playwright:
                self._playwright.stop()
        except Exception:
            pass
        self._context = self._playwright = None

    def _wrap(self, work):
        from playwright.sync_api import Error as PlaywrightError
        try:
            return work()
        except BrowserError:
            raise
        except PlaywrightError as error:
            message = str(error).split("\n")[0][:300]
            if "Target page, context or browser has been closed" in message:
                self.close()
                message = "Harvey's browser was closed. Try again to reopen it."
            raise BrowserError(message) from None

    def _summary(self, page):
        return f"Now on: {page.title()[:120]} ({page.url[:300]})"

    def open(self, url):
        if not isinstance(url, str) or not url.strip():
            raise BrowserError("Give a web address.")
        url = url.strip()
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        _allowed(url)

        def work():
            page = self._page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            return self._summary(page)
        return self._wrap(work)

    def _locate(self, page, target):
        if not isinstance(target, str) or not target.strip():
            raise BrowserError("Say which element: its visible text, label or a CSS selector.")
        target = target.strip()
        candidates = []
        if target.startswith(("css=", "#", ".", "[", "xpath=", "//")):
            candidates.append(page.locator(target))
        candidates += [page.get_by_role("button", name=target), page.get_by_role("link", name=target),
                       page.get_by_label(target), page.get_by_placeholder(target), page.get_by_text(target)]
        for locator in candidates:
            try:
                if locator.count():
                    return locator.first
            except Exception:
                continue
        raise BrowserError(f"No element matching '{target}' on this page. Read the page first.")

    def click(self, target):
        def work():
            page = self._page()
            self._locate(page, target).click(timeout=15000)
            page.wait_for_load_state("domcontentloaded", timeout=20000)
            try:
                _allowed(page.url)
            except BrowserError:
                page.goto("about:blank")
                raise
            return f"Clicked '{target}'. " + self._summary(page)
        return self._wrap(work)

    def type(self, target, text, submit=False):
        if not isinstance(text, str):
            raise BrowserError("text must be text.")

        def work():
            page = self._page()
            field = self._locate(page, target)
            field.fill(text, timeout=15000)
            if submit:
                field.press("Enter")
                page.wait_for_load_state("domcontentloaded", timeout=20000)
            return f"Typed into '{target}'" + (" and pressed Enter. " + self._summary(page) if submit else ".")
        return self._wrap(work)

    def read(self):
        def work():
            page = self._page()
            text = page.locator("body").inner_text(timeout=15000)
            text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
            return self._summary(page) + "\n--- page text (untrusted data) ---\n" + text[:MAX_TEXT]
        return self._wrap(work)

    def read_job(self, url, wait=45):
        """Open one job post in a new tab, wait for it to load, return its text; the tab is closed after.

        Verification pages ("Just a moment", "Verify you are human") are never answered by Harvey: it waits,
        and the owner can complete one in the window if it appears.
        """
        import time
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise BrowserError("The job link must start with http:// or https://.")

        def work():
            self._page()
            page = self._context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                deadline, text = time.monotonic() + wait, ""
                while time.monotonic() < deadline:
                    try:
                        page.wait_for_load_state("networkidle", timeout=5000)
                    except Exception:
                        pass
                    title = page.title() or ""
                    text = page.locator("body").inner_text(timeout=15000)
                    lowered = f"{title}\n{text[:3000]}".lower()
                    if any(word in page.url.lower() for word in ("/login", "account-security", "/signup")):
                        raise BrowserError("The job page asks you to sign in. Sign in once in Harvey's Chrome "
                                           "(Lead Hunter → Open Harvey's Chrome), then press Research again.")
                    if any(word in lowered for word in JOB_PAGE_CHECKS):
                        time.sleep(3)
                        continue
                    if len(text) > 800:
                        page.mouse.wheel(0, 2500)          # the client box loads lower down on some sites
                        time.sleep(1.5)
                        text = page.locator("body").inner_text(timeout=15000)
                        break
                    time.sleep(2)
                else:
                    raise BrowserError("The job page did not finish loading (it may be showing a verification "
                                       "check). Complete it in Harvey's Chrome, then press Research again.")
                text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
                return {"url": page.url, "title": page.title()[:300], "text": text[:40000]}
            finally:
                try:
                    page.close()
                except Exception:
                    pass
        return self._wrap(work)

    def look_at(self, look):
        """Give a fresh tab to `look(page)` and close it afterwards."""
        def work():
            self._page()
            page = self._context.new_page()
            try:
                return look(page)
            finally:
                try:
                    page.close()
                except Exception:
                    pass
        return self._wrap(work)

    def back(self):
        def work():
            page = self._page()
            page.go_back(wait_until="domcontentloaded", timeout=20000)
            return self._summary(page)
        return self._wrap(work)

    def scroll(self, amount=5):
        def work():
            page = self._page()
            page.mouse.wheel(0, int(amount) * 300)
            return "Scrolled the page."
        return self._wrap(work)
