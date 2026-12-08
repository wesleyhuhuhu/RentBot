"""Apartments.com search pages (placards)."""
from __future__ import annotations

from ..browser import goto, scroll_to_bottom
from ..text import find_phone, parse_price

NAME = "apartments"
CITIES = ["santa-barbara-ca", "goleta-ca", "isla-vista-ca", "carpinteria-ca", "montecito-ca"]
PAGES = 3

_EXTRACT = r"""
() => [...document.querySelectorAll('article.placard[data-listingid]')].map(x => {
  const q = s => x.querySelector(s)?.innerText?.trim() || '';
  const img = x.querySelector('.js-placard-photo img, img');
  const txt = x.innerText || '';
  return {
    id: x.dataset.listingid,
    url: x.dataset.url || x.querySelector('a.property-link')?.href || '',
    title: q('.property-title, .js-placardTitle'),
    address: q('.property-address') || x.dataset.streetaddress || '',
    price: q('.property-pricing, .price-range, .priceTextBox, .property-rents') || (txt.match(/\$[\d,]+\+?/) || [''])[0],
    beds: q('.property-beds, .bedTextBox, .bed-range'),
    lease: q('.lease-term-month'),
    specialty: x.dataset.specialty || '',
    image: img ? (img.src || img.dataset.src) : null,
    text: txt.slice(0, 600),
  };
})
"""


def search(page, cfg):
    out, seen = [], set()
    maxp = cfg["search"]["max_price"]
    for city in CITIES:
        for n in range(1, PAGES + 1):
            url = f"https://www.apartments.com/{city}/under-{maxp}/" + (f"{n}/" if n > 1 else "")
            goto(page, url, cfg)
            if page.locator("article.placard").count() == 0:
                break
            scroll_to_bottom(page, cfg, steps=10)
            rows = page.evaluate(_EXTRACT)
            for r in rows:
                if not r["id"] or r["id"] in seen or not r["url"]:
                    continue
                seen.add(r["id"])
                title = r["title"] or r["address"] or r["text"].split("\n")[0]
                out.append({
                    "id": f"apartments:{r['id']}", "source": NAME, "url": r["url"], "title": title,
                    "price": parse_price(r["price"]), "price_text": r["price"], "beds": r["beds"],
                    "address": r["address"] or title, "city": r["address"] or title, "image": r["image"],
                    "lease_text": r["lease"], "raw": r,
                })
            if not page.locator("a.next:not(.disabled)").count():
                break
    return out


def details(page, item, cfg):
    goto(page, item["url"], cfg)
    text = page.evaluate("() => (document.querySelector('#profileV2, main') || document.body).innerText")
    return {"description": text[:7000], "phone": find_phone(text)}
