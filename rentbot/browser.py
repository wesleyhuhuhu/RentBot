"""The browser every source shares.

Two modes (config.toml -> [browser] mode):
  "chrome_profile"  Your own Chrome profile (e.g. C:\\Users\\you\\AppData\\Local\\ChromeTemp), started as a
                    normal Chrome with remote debugging and driven over CDP. Sites see an ordinary Chrome
                    with your cookies and sign-ins, not an automation browser.
  "playwright"      A separate profile in data/browser-profile, launched by Playwright.
"""
from __future__ import annotations

import contextlib
import json
import os
import random
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from .config import resolve


class Blocked(Exception):
    """The site showed a bot check / login wall. We never try to solve these."""


class BrowserError(Exception):
    pass


# ---------------------------------------------------------------- your Chrome profile (CDP)
def find_chrome(cfg_path: str | None = None) -> str:
    candidates = [cfg_path] if cfg_path else []
    for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if os.environ.get(env):
            candidates.append(os.path.join(os.environ[env], "Google", "Chrome", "Application", "chrome.exe"))
    candidates += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                   shutil.which("google-chrome") or "", shutil.which("chrome") or ""]
    for c in candidates:
        if c and Path(c).exists():
            return c
    raise BrowserError("Couldn't find Chrome. Set [browser] chrome_path in config.toml.")


def _cdp_up(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5) as r:
            return "webSocketDebuggerUrl" in json.loads(r.read())
    except Exception:
        return False


def start_chrome(cfg: dict, *, visible: bool, urls: list[str] | None = None) -> bool:
    """Make sure Chrome with your profile is listening for remote debugging.
    Returns True if we started it (so we should close it afterwards)."""
    b = cfg["browser"]
    port = int(b.get("debug_port", 9222))
    if _cdp_up(port):
        return False
    data_dir = os.path.expandvars(os.path.expanduser(b["chrome_user_data_dir"]))
    if not Path(data_dir).is_dir():
        raise BrowserError(f"Chrome profile folder not found: {data_dir}")
    args = [find_chrome(b.get("chrome_path") or None), f"--remote-debugging-port={port}",
            f"--user-data-dir={data_dir}", "--no-first-run", "--no-default-browser-check"]
    if b.get("chrome_profile"):
        args.append(f"--profile-directory={b['chrome_profile']}")
    if not visible and b.get("offscreen", True):
        args.append("--window-position=-2400,-2400")
    args += urls or ["about:blank"]
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(args, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        time.sleep(0.5)
        if _cdp_up(port):
            return True
    raise BrowserError(
        "Chrome didn't open its debugging port. This usually means Chrome is already open with the "
        f"{Path(data_dir).name} profile (started normally). Close those Chrome windows and try again.")


def close_chrome(browser) -> None:
    """Shut Chrome down cleanly so cookies and sign-ins are saved."""
    try:
        browser.new_browser_cdp_session().send("Browser.close")
    except Exception:
        pass


class _CdpContext:
    """Looks like a Playwright context to the rest of the code; opens and closes only our own tabs."""

    def __init__(self, ctx):
        self._ctx = ctx
        self._ours: list[Page] = []

    @property
    def pages(self) -> list[Page]:
        return self._ours

    def new_page(self) -> Page:
        p = self._ctx.new_page()
        self._ours.append(p)
        return p

    def close_ours(self) -> None:
        for p in self._ours:
            with contextlib.suppress(Exception):
                p.close()


# ---------------------------------------------------------------- entry point
@contextlib.contextmanager
def open_browser(cfg: dict, *, visible: bool = False):
    b = cfg["browser"]
    with sync_playwright() as pw:
        if b.get("mode", "playwright") == "chrome_profile":
            started = start_chrome(cfg, visible=visible)
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{int(b.get('debug_port', 9222))}")
            ctx = _CdpContext(browser.contexts[0] if browser.contexts else browser.new_context())
            try:
                yield ctx
            finally:
                ctx.close_ours()
                if started and b.get("close_chrome_when_done", True):
                    close_chrome(browser)
            return

        args = ["--disable-blink-features=AutomationControlled"]
        if b.get("offscreen", True) and not visible:
            args.append("--window-position=-2400,-2400")
        kwargs = dict(
            user_data_dir=str(resolve(b.get("profile_dir", "data/browser-profile"))),
            headless=bool(b.get("headless", False)) and not visible,
            args=args, viewport={"width": 1366, "height": 900},
            locale="en-US", timezone_id="America/Los_Angeles",
        )
        if b.get("channel"):
            kwargs["channel"] = b["channel"]
        try:
            ctx = pw.chromium.launch_persistent_context(**kwargs)
        except Exception:
            kwargs.pop("channel", None)  # Chrome not installed -> bundled Chromium
            ctx = pw.chromium.launch_persistent_context(**kwargs)
        try:
            yield ctx
        finally:
            ctx.close()


def pause(cfg: dict, factor: float = 1.0, page: Page | None = None) -> None:
    ms = cfg["browser"].get("slow_ms", 1200) * factor
    ms = ms + random.uniform(0, ms * 0.6)
    if page is not None:
        page.wait_for_timeout(ms)  # keeps Playwright answering Chrome while we wait (a plain sleep stalls iframes)
    else:
        time.sleep(ms / 1000)


def goto(page: Page, url: str, cfg: dict, wait: str = "domcontentloaded", timeout: int = 45000) -> None:
    resp = page.goto(url, wait_until=wait, timeout=timeout)
    pause(cfg, page=page)
    title = (page.title() or "").lower()
    if (resp is not None and resp.status in (403, 429)) or "access to this page has been denied" in title \
            or "are you a robot" in title or "captcha" in title or page.locator("#px-captcha").count():
        raise Blocked(f"{url} -> bot check (HTTP {resp.status if resp else '?'})")


def _pointer_to_center(page: Page) -> None:
    """Wheel events scroll whatever is under the pointer; park it over the results, not a sidebar."""
    vp = page.viewport_size or page.evaluate("({width: innerWidth, height: innerHeight})")
    page.mouse.move(vp["width"] * 0.62, vp["height"] * 0.6)


def scroll_to_bottom(page: Page, cfg: dict, steps: int = 12, until_stable: str | None = None,
                     max_steps: int = 60) -> None:
    """Scroll gradually so lazy-loaded cards render. With until_stable (a CSS selector), keep going
    while new matching elements keep appearing, up to max_steps."""
    last, still = -1, 0
    _pointer_to_center(page)
    for i in range(max_steps if until_stable else steps):
        page.mouse.wheel(0, 1400)
        page.wait_for_timeout(450 + random.random() * 400)
        if until_stable:
            n = page.locator(until_stable).count()
            still = still + 1 if n == last else 0
            last = n
            if i >= steps and still >= 4:  # nothing new after several scrolls: end of results
                break
    pause(cfg, 0.5, page=page)
