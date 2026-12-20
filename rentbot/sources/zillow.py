"""Zillow rentals, read from each city page's embedded search data (__NEXT_DATA__).

Zillow uses PerimeterX bot protection. If it shows a "press and hold" check, this source is
skipped for that run; open Zillow in the bot's browser (login.bat) and pass the check yourself.
"""
from __future__ import annotations

import json
import re

from ..browser import Blocked, goto
from ..text import find_phone, parse_price

NAME = "zillow"
CITIES = ["santa-barbara-ca", "goleta-ca", "isla-vista-ca", "carpinteria-ca", "montecito-ca"]
PAGES = 1  # each extra page raises the odds of a bot check

_DATA = r"""
() => {
  const el = document.getElementById('__NEXT_DATA__');
  if (!el) return null;
  const j = JSON.parse(el.textContent);
  const s = j.props?.pageProps?.searchPageState?.cat1?.searchResults;
  return s ? (s.listResults || []) : [];
}
"""


def _abs(u: str | None) -> str | None:
    if not u:
        return None
    return u if u.startswith("http") else "https://www.zillow.com" + u


def to_item(r: dict) -> dict | None:
    home = (r.get("hdpData") or {}).get("homeInfo") or {}
    if r.get("isBuilding") or r.get("units"):
        units = r.get("units") or []
        prices = [p for p in (parse_price(u.get("price")) for u in units) if p]
        price = min(prices) if prices else parse_price(r.get("price"))
        beds = ", ".join(sorted({f"{u.get('beds')}bd" for u in units if u.get("beds") is not None}))
        room = any(u.get("roomForRent") for u in units)
        price_text = " / ".join(f"{u.get('beds')}bd {u.get('price')}" for u in units[:4])
    else:
        price = r.get("unformattedPrice") or home.get("price") or parse_price(r.get("price"))
        price = int(price) if price else None
        beds = f"{r.get('beds') or home.get('bedrooms') or '?'}bd {r.get('baths') or home.get('bathrooms') or '?'}ba"
        room = bool(r.get("roomForRent") or home.get("homeType") == "ROOM")
        price_text = r.get("price") or ""
    ll = r.get("latLong") or {}
    zid = r.get("zpid") or r.get("id") or r.get("lotId")
    url = _abs(r.get("detailUrl"))
    if not zid or not url:
        return None
    return {
        "id": f"zillow:{zid}", "source": NAME, "url": url,
        "title": r.get("buildingName") or r.get("statusText") or r.get("address"),
        "price": price, "price_text": price_text, "beds": beds,
        "address": r.get("address"), "city": r.get("addressCity"),
        "lat": ll.get("latitude") or home.get("latitude"), "lng": ll.get("longitude") or home.get("longitude"),
        "image": r.get("imgSrc"), "kind_hint": "room" if room else None,
        "posted": f"{home['daysOnZillow']}d on Zillow" if home.get("daysOnZillow") is not None else None,
        "raw": {k: r.get(k) for k in ("zpid", "detailUrl", "price", "units", "statusText", "address")},
    }


def search(page, cfg):
    out, seen = [], set()
    for city in CITIES:
        for n in range(1, PAGES + 1):
            url = f"https://www.zillow.com/{city}/rentals/" + (f"{n}_p/" if n > 1 else "")
            try:
                goto(page, url, cfg)
                data = page.evaluate(_DATA)
                if data is None:
                    raise Blocked("Zillow page had no search data (likely a bot check)")
            except Blocked:
                if out:  # keep what we already got; stop before Zillow gets stricter
                    return out
                raise
            for r in data:
                it = to_item(r)
                if it and it["id"] not in seen:
                    seen.add(it["id"])
                    out.append(it)
            if len(data) < 30:
                break
    return out


def details(page, item, cfg):
    goto(page, item["url"], cfg)
    text = page.evaluate("() => (document.querySelector('main') || document.body).innerText")
    # Lease terms often live in the embedded data rather than visible text.
    nd = page.evaluate("() => document.getElementById('__NEXT_DATA__')?.textContent || ''")
    for key in ("leaseTerm", "leaseTerms", "description"):
        # Values can be JSON-in-JSON (escaped), so match both quoting styles.
        m = re.search(r'\\?"' + key + r'\\?"\s*:\s*\\?"((?:[^"\\]|\\.){1,3000}?)\\?"', nd)
        if m:
            try:
                text += "\nlease info: " + json.loads('"' + m.group(1).replace('\\\\', '\\') + '"')
            except Exception:
                text += "\nlease info: " + m.group(1)
    return {"description": text[:6000], "phone": find_phone(text)}
