"""Facebook Marketplace property rentals. Needs you signed in once (run login.bat)."""
from __future__ import annotations

import logging
import random
import re

from ..browser import Blocked, _pointer_to_center, goto
from ..text import find_phone, parse_price

NAME = "facebook"
log = logging.getLogger("rentbot.facebook")
CITY_SLUG = "santabarbara"
MAX_SCROLLS = 80
BADGES = {"just listed", "price dropped", "sponsored", "new listing", "pending", "sold"}

_EXTRACT = r"""
() => {
  const seen = new Set(), out = [];
  for (const a of document.querySelectorAll('a[href*="/marketplace/item/"]')) {
    const m = a.href.match(/\/marketplace\/item\/(\d+)/);
    if (!m || seen.has(m[1])) continue;
    seen.add(m[1]);
    const img = a.querySelector('img');
    out.push({id: m[1], text: a.innerText, image: img ? img.src : null});
  }
  return out;
}
"""


def _signed_out(page) -> bool:
    return "/login" in page.url or (page.locator('input[name="email"]').count() > 0
                                    and page.locator('input[name="pass"]').count() > 0)


def _parse_card(text: str) -> dict:
    lines = [l.strip() for l in text.split("\n") if l.strip() and l.strip().lower() not in BADGES]
    price_line = next((l for l in lines if "$" in l or l.lower() == "free"), "")
    loc = next((l for l in reversed(lines) if re.search(r",\s*[A-Z]{2}$", l)), "")
    rest = [l for l in lines if l not in (price_line, loc) and not re.fullmatch(r"[\d,$\s]+", l)]
    title = rest[0] if rest else ""
    beds = next((l for l in rest[1:] if re.search(r"\b(beds?|baths?|br|ba)\b", l, re.I)), "")
    return {"price_text": price_line, "price": parse_price(price_line), "city": loc, "title": title, "beds": beds}


def search(page, cfg):
    url = (f"https://www.facebook.com/marketplace/{CITY_SLUG}/propertyrentals"
           f"?maxPrice={cfg['search']['max_price']}&exact=false&sortBy=creation_time_descend")
    goto(page, url, cfg)
    if _signed_out(page):
        raise Blocked("Not signed in to Facebook — run login.bat once and sign in.")
    if "/marketplace/category/" in page.url:
        # Facebook ignored the city and used your account's location; results outside the
        # SB area are filtered out below, so set Marketplace's location to Santa Barbara once.
        log.warning("Facebook redirected to %s — set your Marketplace location to Santa Barbara", page.url)
    page.wait_for_selector('a[href*="/marketplace/item/"]', timeout=25000)
    # Collect while scrolling: Facebook can drop cards that scrolled far out of view.
    cards: dict[str, dict] = {}
    _pointer_to_center(page)
    quiet = 0
    for step in range(MAX_SCROLLS):
        before = len(cards)
        for r in page.evaluate(_EXTRACT):
            cards.setdefault(r["id"], r)
        quiet = quiet + 1 if len(cards) == before else 0
        if step >= 6 and quiet >= 5:  # nothing new for several scrolls: end of results
            break
        page.mouse.wheel(0, 1600)
        page.evaluate("window.scrollBy(0, 400)")  # in case the pointer isn't over the feed
        page.wait_for_timeout(700 + random.random() * 500)
    log.info("facebook: %d cards after %d scrolls", len(cards), step + 1)
    out = []
    for r in cards.values():
        c = _parse_card(r["text"])
        out.append({
            "id": f"facebook:{r['id']}", "source": NAME,
            "url": f"https://www.facebook.com/marketplace/item/{r['id']}/",
            "image": r["image"], "address": c["city"], "require_area_match": True, "raw": r, **c,
        })
    return out


_DETAIL = r"""
() => {
  const main = document.querySelector('div[role="main"]') || document.body;
  const full = main.innerText;
  // Seller box: "Joined Facebook in 2019" (read before trimming the related-listings section)
  const jm = full.match(/Joined Facebook in (\d{4})/i);
  let t = full;
  for (const stop of ["Today's picks", 'Similar listings', 'Related listings', 'Sponsored', 'More from this seller']) {
    const i = t.indexOf(stop);
    if (i > 200) t = t.slice(0, i);
  }
  return {text: t, joined: jm ? jm[1] : null,
          unavailable: /This listing (is no longer available|isn't available)/i.test(t)};
}
"""


def details(page, item, cfg):
    goto(page, item["url"], cfg)
    if _signed_out(page):
        raise Blocked("Facebook signed out")
    try:
        page.get_by_role("button", name=re.compile(r"See more", re.I)).first.click(timeout=2500)
    except Exception:
        pass
    d = page.evaluate(_DETAIL)
    if d["unavailable"]:
        return {"gone": True}
    return {"description": d["text"][:6000], "phone": find_phone(d["text"]),
            "seller_joined": d["joined"] or "?"}   # "?" = not shown; checked, don't re-check
