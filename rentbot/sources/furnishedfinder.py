"""Furnished Finder: furnished monthly (mid-term) rentals — a natural fit for a Dec–May stay."""
from __future__ import annotations

import re

from ..browser import goto, scroll_to_bottom
from ..text import parse_available, parse_price

NAME = "furnishedfinder"
CITIES = ["us--ca--santa-barbara", "us--ca--goleta", "us--ca--isla-vista", "us--ca--carpinteria", "us--ca--montecito"]

_EXTRACT = r"""
() => {
  const seen = new Set(), out = [];
  for (const a of document.querySelectorAll('a[href*="/property/"]')) {
    const m = a.href.match(/\/property\/([\w-]+)/);
    if (!m || seen.has(m[1])) continue;
    // Walk up to the card that holds the price.
    let el = a;
    for (let i = 0; i < 7 && el && !/\/month/.test(el.innerText || ''); i++) el = el.parentElement;
    if (!el) continue;
    seen.add(m[1]);
    const img = el.querySelector('img');
    out.push({id: m[1], url: a.href.split('?')[0], text: el.innerText, image: img ? img.src : null});
  }
  return out;
}
"""


def _parse(text: str) -> dict:
    lines = [l.strip() for l in text.split("\n") if l.strip() and l.strip().lower() not in ("fast responder", "new")]
    price_line = next((l for l in lines if "/month" in l), "")
    city = next((l for l in lines if re.search(r",\s*CA$", l)), "")
    ptype = next((l for l in lines if re.fullmatch(r"(Room - )?(House|Apartment|Condo|Townhouse|Cottage|Studio|Guest House|Duplex|Room|[A-Z][a-z]+)", l)), "")
    idx = lines.index(city) if city in lines else -1
    title = lines[idx - 1] if idx > 0 else (lines[1] if len(lines) > 1 else "")
    beds = " · ".join(l for l in lines if re.search(r"bed|bath", l, re.I))
    avail = next((l for l in lines if l.lower().startswith("available")), "")
    return {"title": title, "city": city, "price_text": price_line, "price": parse_price(price_line),
            "beds": beds, "available": parse_available(avail), "kind_hint": "room" if ptype.startswith("Room") else "unit",
            "ptype": ptype}


def search(page, cfg):
    out, seen = [], set()
    for city in CITIES:
        goto(page, f"https://www.furnishedfinder.com/housing/{city}", cfg)
        scroll_to_bottom(page, cfg, steps=8)
        for r in page.evaluate(_EXTRACT):
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            c = _parse(r["text"])
            out.append({
                "id": f"furnishedfinder:{r['id']}", "source": NAME, "url": r["url"], "image": r["image"],
                "address": c["city"], "lease_text": "Furnished monthly rental", "raw": r, **c,
            })
    return out


def details(page, item, cfg):
    return {}  # Monthly stays already fit; messaging requires a Furnished Finder account.
