"""Facebook Marketplace property rentals. Needs you signed in once (run login.bat)."""
from __future__ import annotations

import re

from ..browser import Blocked, goto, scroll_to_bottom
from ..text import find_phone, parse_price

NAME = "facebook"
CITY_SLUG = "santabarbara"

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
    return "/login" in page.url or page.locator('input[name="email"]').count() > 0 \
        or "/marketplace/category/" in page.url  # logged-out visitors get bounced to a generic page


def _parse_card(text: str) -> dict:
    lines = [l.strip() for l in text.split("\n") if l.strip()]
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
    page.wait_for_selector('a[href*="/marketplace/item/"]', timeout=25000)
    scroll_to_bottom(page, cfg, steps=14)
    out = []
    for r in page.evaluate(_EXTRACT):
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
  let t = main.innerText;
  for (const stop of ["Today's picks", 'Similar listings', 'Related listings', 'Sponsored', 'More from this seller']) {
    const i = t.indexOf(stop);
    if (i > 200) t = t.slice(0, i);
  }
  return {text: t, unavailable: /This listing (is no longer available|isn't available)/i.test(t)};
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
    return {"description": d["text"][:6000], "phone": find_phone(d["text"])}
