"""Open the bot's browser so you can sign in to Facebook (and clear any Zillow check).

    python -m rentbot.login

With [browser] mode = "chrome_profile" this opens your own Chrome profile (e.g. ChromeTemp) as a
plain Chrome window. Nothing is connected to it while you use it, so sites load normally; RentBot
only connects at the end to close Chrome cleanly so your sign-ins are saved.
"""
from __future__ import annotations

import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

from .browser import close_chrome, open_browser, start_chrome
from .config import load

PAGES = [
    "https://www.facebook.com/marketplace/santabarbara/propertyrentals",
    "https://www.zillow.com/santa-barbara-ca/rentals/",
    "https://www.apartments.com/santa-barbara-ca/",
]

MSG = ("\nA Chrome window opened.\n"
       " 1. Facebook tab: make sure you're signed in (tick 'remember me' if asked).\n"
       " 2. Zillow / Apartments.com tabs: if one shows 'press and hold' or a check, complete it yourself.\n"
       "Then come back here and press Enter to save and close.")


def _open_tab(port: int, url: str) -> None:
    """Open a tab through Chrome's own debugging endpoint (no lingering connection)."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?{urllib.parse.quote(url, safe=':/?=&')}", method="PUT")
    urllib.request.urlopen(req, timeout=5).read()


def main() -> None:
    cfg = load()
    b = cfg["browser"]
    if b.get("mode") == "chrome_profile":
        port = int(b.get("debug_port", 9222))
        started = start_chrome(cfg, visible=True, urls=PAGES[:1])
        for url in (PAGES[1:] if started else PAGES):  # add the other tabs
            _open_tab(port, url)
        print(MSG)
        input()
        if started:
            with sync_playwright() as pw:
                close_chrome(pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}"))
            print("Saved. Chrome closed.")
        return
    with open_browser(cfg, visible=True) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(PAGES[0])
        for url in PAGES[1:]:
            ctx.new_page().goto(url)
        print(MSG)
        input()


if __name__ == "__main__":
    main()
