"""Craigslist Santa Barbara: apartments (apa), sublets/temporary (sub), rooms (roo)."""
from __future__ import annotations

import re

from ..browser import goto, scroll_to_bottom
from ..text import find_phone, parse_price

NAME = "craigslist"
CATEGORIES = {"apa": "unit", "sub": "sublet", "roo": "room"}

_EXTRACT = r"""
() => {
  let ld = [];
  try { ld = JSON.parse(document.getElementById('ld_searchpage_results').textContent)
               .itemListElement.map(x => x.item); } catch (e) {}
  const used = new Set();
  return [...document.querySelectorAll('.cl-search-result')].map(c => {
    const a = c.querySelector('a.posting-title, a.cl-app-anchor, a.main');
    const title = c.getAttribute('title') || c.querySelector('.label')?.textContent || '';
    let geo = null;
    const i = ld.findIndex((x, k) => !used.has(k) && x.name === title);
    if (i >= 0) { used.add(i); geo = ld[i]; }
    const img = [...c.querySelectorAll('img')].map(x => x.src).find(s => s.startsWith('http'));
    return {pid: c.dataset.pid, url: a ? a.href : null, title,
            price: c.querySelector('.priceinfo')?.textContent || '',
            beds: c.querySelector('.housing-meta')?.textContent || '',
            location: c.querySelector('.result-location')?.textContent || '',
            posted: c.querySelector('.result-posted-date')?.textContent || '',
            image: img || null, lat: geo?.latitude ?? null, lng: geo?.longitude ?? null};
  });
}
"""


def search(page, cfg):
    out = []
    for cat, kind in CATEGORIES.items():
        url = (f"https://santabarbara.craigslist.org/search/{cat}?max_price={cfg['search']['max_price']}"
               f"&postal=93101&search_distance=13&sort=date")
        goto(page, url, cfg)
        page.wait_for_selector(".cl-search-result", timeout=20000)
        scroll_to_bottom(page, cfg, steps=8)
        for r in page.evaluate(_EXTRACT):
            if not r.get("pid") or not r.get("url"):
                continue
            out.append({
                "id": f"craigslist:{r['pid']}", "source": NAME, "url": r["url"].split("#")[0],
                "title": r["title"].strip(), "price": parse_price(r["price"]), "price_text": r["price"],
                "beds": re.sub(r"(br)(\d)", r"\1 · \2", r["beds"].strip()), "city": r["location"].strip(), "address": r["location"].strip(),
                "lat": r["lat"], "lng": r["lng"], "image": r["image"], "posted": r["posted"],
                "kind_hint": kind, "raw": r,
            })
    return out


_DETAIL = r"""
() => ({
  body: document.querySelector('#postingbody')?.innerText || '',
  attrs: [...document.querySelectorAll('.attrgroup')].map(e => e.innerText).join('\n'),
  posted: document.querySelector('.postinginfos time, time.date')?.getAttribute('datetime') || '',
  lat: document.querySelector('#map')?.dataset.latitude || null,
  lng: document.querySelector('#map')?.dataset.longitude || null,
  removed: !!document.querySelector('.removed') || /This posting has (been deleted|expired)/i.test(document.body.innerText),
})
"""


def details(page, item, cfg):
    goto(page, item["url"], cfg)
    d = page.evaluate(_DETAIL)
    if d["removed"]:
        return {"gone": True}
    email = None
    # Revealing the relay address means clicking "reply", which can show a captcha. Only worth it
    # when RentBot emails landlords for you; otherwise you reply from the listing yourself.
    reveal = cfg["sources"].get("craigslist_reveal_email", False)
    try:
        btn = page.locator("button.reply-button")
        if reveal and btn.count():
            btn.first.click()
            hdr = page.locator(".reply-option-header", has_text="email")
            hdr.first.wait_for(timeout=8000)
            hdr.first.click()
            link = page.locator('.reply-email-address a[href^="mailto:"]')
            link.first.wait_for(timeout=8000)
            email = link.first.get_attribute("href").split(":", 1)[1].split("?", 1)[0]
    except Exception:
        email = None
    text = f"{d['body']}\n{d['attrs']}"
    out = {"description": text.strip(), "contact_email": email, "phone": find_phone(d["body"])}
    if d["posted"]:
        out["posted"] = d["posted"][:16]
    if d["lat"] and item.get("lat") is None:
        out["lat"], out["lng"] = float(d["lat"]), float(d["lng"])
    return out
