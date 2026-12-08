"""Rent.com, read from each city page's embedded data (__NEXT_DATA__)."""
from __future__ import annotations

from ..browser import Blocked, goto
from ..text import find_phone

NAME = "rentcom"
CITIES = ["santa-barbara", "goleta", "isla-vista", "carpinteria", "montecito"]
PAGES = 3

_DATA = r"""
() => {
  const el = document.getElementById('__NEXT_DATA__');
  if (!el) return null;
  const ls = JSON.parse(el.textContent).props?.pageProps?.pageData?.location?.listingSearch;
  if (!ls) return {listings: [], fm: []};
  return {listings: ls.listings || [], fm: ls.filterMatchResults || [], total: ls.total};
}
"""


def to_item(l: dict, fm: dict | None) -> dict | None:
    if not l.get("id") or not l.get("urlPathname"):
        return None
    pr = l.get("priceRange") or {}
    low = (fm or {}).get("prices", {}).get("low") if fm else None
    price = low or pr.get("min") or (int(l["price"]) if str(l.get("price") or "").isdigit() else None)
    loc = l.get("location") or {}
    photo = (l.get("photos") or [{}])[0].get("id")
    terms = l.get("leasingTerms") or []
    lease_text = " ".join(str(t) for t in terms) if terms else ""
    if l.get("specialTerms"):
        lease_text += f" {l['specialTerms']}"
    return {
        "id": f"rentcom:{l['id']}", "source": NAME, "url": "https://www.rent.com" + l["urlPathname"],
        "title": l.get("name") or l.get("addressFull"), "price": price, "price_text": l.get("priceText"),
        "beds": l.get("bedText"), "address": l.get("addressFull"), "city": loc.get("city"),
        "lat": loc.get("lat"), "lng": loc.get("lng"),
        "image": f"https://i.rent.com/t_3x2_fixed_webp_lg/{photo}" if photo else None,
        "available": (fm or {}).get("availableDate"), "lease_text": lease_text.strip(),
        "posted": (l.get("updatedAt") or "")[:10] or None,
        "raw": {k: l.get(k) for k in ("id", "name", "priceText", "bedText", "addressFull", "leasingTerms")},
    }


def search(page, cfg):
    out, seen = [], set()
    maxp = cfg["search"]["max_price"]
    for city in CITIES:
        for n in range(1, PAGES + 1):
            url = f"https://www.rent.com/california/{city}-apartments?max_price={maxp}" + (f"&page={n}" if n > 1 else "")
            goto(page, url, cfg)
            data = page.evaluate(_DATA)
            if data is None:
                raise Blocked("Rent.com page had no data")
            fm = {f.get("listingId"): f for f in data["fm"]}
            new = 0
            for l in data["listings"]:
                it = to_item(l, fm.get(l.get("id")))
                if it and it["id"] not in seen:
                    seen.add(it["id"])
                    out.append(it)
                    new += 1
            if new == 0 or len(data["listings"]) < 25:
                break
    return out


def details(page, item, cfg):
    goto(page, item["url"], cfg)
    text = page.evaluate("() => (document.querySelector('main') || document.body).innerText")
    return {"description": text[:7000], "phone": find_phone(text)}
