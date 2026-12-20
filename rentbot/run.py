"""One scrape pass: search every source, store new listings, read details, ask about short leases.

    python -m rentbot.run                 # all enabled sources
    python -m rentbot.run --only craigslist facebook
    python -m rentbot.run --visible       # watch the browser work
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import traceback

from . import db, messaging
from . import lock as runlock
from .browser import Blocked, open_browser
from .cloud import Cloud, CloudError
from .config import DATA, load
from .sources import apartments, craigslist, facebook, furnishedfinder, rentcom, zillow
from .text import area_check, classify_lease, detect_kind, find_email, parse_available

SOURCES = [craigslist, facebook, furnishedfinder, rentcom, apartments, zillow]
log = logging.getLogger("rentbot")


def keep(it: dict, cfg: dict) -> tuple[bool, str]:
    maxp = cfg["search"]["max_price"]
    if it.get("price") is not None and it["price"] > maxp:
        return False, "over budget"
    if it.get("price") is None and it["source"] in ("facebook", "craigslist"):
        return False, "no price"
    inside = area_check(cfg, it.get("lat"), it.get("lng"), it.get("city") or "", it.get("address") or "", it.get("title") or "")
    if inside is False or (inside is None and it.get("require_area_match")):
        return False, "outside area"
    kind = detect_kind(it.get("title") or "", it.get("lease_text") or "", it.get("kind_hint"))
    if kind not in cfg["search"].get("kinds", ["unit", "room", "sublet"]):
        return False, f"kind {kind}"
    it["kind"] = kind
    return True, ""


def new_account(cfg: dict, joined: str | None) -> bool:
    """Facebook seller whose account is newer than [facebook] skip_sellers_joined_since."""
    since = cfg.get("facebook", {}).get("skip_sellers_joined_since")
    return bool(since and joined and str(joined).isdigit() and int(joined) >= int(since))


def apply_details(con, cfg: dict, row: dict, d: dict) -> dict:
    if d.get("gone"):
        db.update(con, row["id"], active=0, details_fetched=1)
        return {**row, "active": 0}
    desc = d.get("description") or ""
    try:
        raw = json.loads(row.get("raw") or "null") or {}
    except ValueError:
        raw = {}
    card_lease = ""
    if isinstance(raw, dict):
        card_lease = " ".join(str(x) for x in (raw.get("lease"), raw.get("leasingTerms")) if x)
    blob = "\n".join(x for x in (row.get("title"), row.get("price_text"), card_lease, desc) if x)
    lease_class, lease_label = classify_lease(blob)
    if row["source"] == "furnishedfinder":
        lease_class, lease_label = "short_ok", "Furnished monthly"
    fields = {
        "details_fetched": 1,
        "description": desc[:8000] or row.get("description"),
        "lease_class": lease_class, "lease_label": lease_label,
        "contact_email": d.get("contact_email") or row.get("contact_email") or (find_email(desc) if row["source"] != "facebook" else None),
        "phone": d.get("phone") or row.get("phone"),
        "available": row.get("available") or parse_available(desc),
        "kind": detect_kind(row.get("title") or "", desc, row.get("kind") if row.get("kind") != "unit" else None),
    }
    for k in ("posted", "lat", "lng", "seller_joined"):
        if d.get(k):
            fields[k] = d[k]
    late = fields["available"] and fields["available"] > cfg["search"]["move_in_by"]
    if late and row.get("status") == "new":
        fields["status"] = "dismissed"
        fields["notes"] = _note(row, f"auto-dismissed: available {fields['available']} (after move_in_by)")
    if row.get("status") == "new" and new_account(cfg, fields.get("seller_joined")):
        fields["status"] = "dismissed"
        fields["notes"] = _note(row, f"auto-dismissed: seller joined Facebook in {fields['seller_joined']} (likely spam)")
    db.update(con, row["id"], **fields)
    if fields.get("status") == "dismissed":  # no landlord question for auto-dismissed places
        con.execute("UPDATE messages SET status='skipped', error='listing dismissed' "
                    "WHERE listing_id=? AND status IN ('queued','needs_action')", (row["id"],))
    return {**row, **fields}


def _note(row: dict, text: str) -> str:
    return f"{row.get('notes') or ''}\n{text}".strip()


def run(only: list[str] | None = None, visible: bool = False) -> dict:
    cfg = load()
    con = db.connect()
    started = db.now()
    summary: dict = {"sources": {}}
    new_rows: list[dict] = []
    enabled = [m for m in SOURCES if cfg["sources"].get(m.NAME, True) and (not only or m.NAME in only)]

    cloud = Cloud(cfg)
    if cloud.enabled:  # pick up phone-side dismissals first so we don't message those places
        try:
            cloud.pull_changes(con)
            cloud.heartbeat(True, messaging.smtp_ready(cfg))
        except CloudError as e:
            log.error("cloud pull failed (continuing locally): %s", e)

    with open_browser(cfg, visible=visible) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for mod in enabled:
            s = summary["sources"][mod.NAME] = {"found": 0, "kept": 0, "new": 0, "details": 0, "error": None, "dropped": {}}
            log.info("searching %s", mod.NAME)
            try:
                items = mod.search(page, cfg)
            except Blocked as e:
                s["error"] = f"blocked: {e}"
                log.warning("%s blocked: %s", mod.NAME, e)
                continue
            except Exception as e:  # noqa: BLE001 — one broken site shouldn't stop the others
                s["error"] = f"{type(e).__name__}: {e}"[:300]
                log.error("%s failed:\n%s", mod.NAME, traceback.format_exc())
                continue
            s["found"] = len(items)
            seen = set()
            for it in items:
                ok, why = keep(it, cfg)
                if not ok:
                    s["dropped"][why] = s["dropped"].get(why, 0) + 1
                    if why == "outside area":
                        s.setdefault("outside_examples", [])
                        if len(s["outside_examples"]) < 5:
                            s["outside_examples"].append(it.get("city") or it.get("address") or "")
                    continue
                s["kept"] += 1
                seen.add(it["id"])
                if db.upsert(con, it):
                    s["new"] += 1
                    lc, ll = classify_lease(f"{it.get('title', '')}\n{it.get('lease_text', '')}")
                    db.update(con, it["id"], kind=it["kind"], lease_class=lc, lease_label=ll,
                              available=it.get("available"))
            if items:  # only age out listings after a successful search
                db.mark_missing(con, mod.NAME, seen)
            con.commit()

            # Open each not-yet-read listing once for description, lease terms, contact email.
            limit = int(cfg["sources"].get(f"max_details_{mod.NAME}", cfg["sources"].get("max_details_per_source", 40)))
            if mod.NAME == "facebook":
                # Every Facebook listing is opened once to check the seller's account age, including
                # ones read before that check existed (seller_joined still empty) that you haven't sorted.
                todo = db.rows(con, "SELECT * FROM listings WHERE source=? AND active=1 AND "
                                    "((details_fetched=0 AND status<>'dismissed') OR (seller_joined IS NULL AND status='new')) "
                                    "ORDER BY first_seen DESC LIMIT ?", mod.NAME, limit)
            else:
                todo = db.rows(con, "SELECT * FROM listings WHERE source=? AND details_fetched=0 AND active=1 "
                                    "AND status<>'dismissed' ORDER BY first_seen DESC LIMIT ?", mod.NAME, limit)
            for row in todo:
                try:
                    d = mod.details(page, row, cfg)
                except Blocked as e:
                    s["error"] = f"details blocked: {e}"
                    break
                except Exception as e:  # noqa: BLE001
                    log.warning("details failed for %s: %s", row["url"], e)
                    db.update(con, row["id"], details_fetched=2)  # don't retry forever
                    continue
                row = apply_details(con, cfg, row, d)
                s["details"] += 1
                if mod.NAME == "facebook":
                    j = row.get("seller_joined")
                    key = "seller_new_account" if new_account(cfg, j) else ("seller_year_unknown" if j in (None, "?") else "seller_ok")
                    s[key] = s.get(key, 0) + 1
                messaging.queue_inquiry(con, cfg, row)
                con.commit()

        cur = {r["id"] for r in db.rows(con, "SELECT id FROM listings WHERE first_seen>=?", started)}
        new_rows = db.rows(con, "SELECT * FROM listings WHERE first_seen>=? AND status<>'dismissed' AND active=1", started)
        summary["new_total"] = len(cur)

    summary["emails"] = messaging.send_queued(con, cfg)
    try:
        summary["digest"] = messaging.send_digest(cfg, new_rows, summary, dashboard_link(cfg))
    except Exception as e:  # noqa: BLE001
        summary["digest"] = f"failed: {e}"
    finished = db.now()
    con.execute("INSERT INTO runs (started, finished, summary) VALUES (?,?,?)", (started, finished, json.dumps(summary)))
    con.commit()
    if cloud.enabled:
        try:
            cloud.push_all_listings(con)
            cloud.push_changes(con)
            cloud.push_run(started, finished, summary)
            cloud.heartbeat(False, messaging.smtp_ready(cfg))
        except CloudError as e:
            log.error("cloud sync after run failed: %s", e)
    return summary


def dashboard_link(cfg: dict) -> str:
    url = cfg.get("cloud", {}).get("dashboard_url")
    if url and cfg.get("cloud", {}).get("supabase_url"):
        return url
    d = cfg["dashboard"]
    host = "localhost" if d.get("host") in ("0.0.0.0", "127.0.0.1") else d.get("host")
    return f"http://{host}:{d.get('port', 8765)}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", help="source names: " + ", ".join(m.NAME for m in SOURCES))
    ap.add_argument("--visible", action="store_true", help="show the browser window")
    a = ap.parse_args(argv)
    DATA.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(DATA / "rentbot.log", encoding="utf-8"),
                                  logging.StreamHandler(sys.stdout)])
    if not runlock.acquire():
        log.warning("another search is in progress; exiting")
        return 0
    try:
        summary = run(a.only, a.visible)
    finally:
        runlock.release()
    log.info("done: %s", json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
