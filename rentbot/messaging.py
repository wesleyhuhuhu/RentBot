"""Short-lease inquiries (auto-email or one-click queue) and the new-listings digest."""
from __future__ import annotations

import html
import smtplib
import ssl
from email.message import EmailMessage

from . import db

# Where a non-email inquiry has to be sent from (shown in the dashboard's Messages tab).
CHANNEL_HINT = {
    "facebook": "Open the listing → Message seller → paste",
    "zillow": "Open the listing → Request a tour / Contact → paste in the message box",
    "apartments": "Open the listing → Message / Check availability → paste",
    "rentcom": "Open the listing → Check availability / Email property → paste",
    "craigslist": "Open the listing → reply (no email was shown, may be phone/text only)",
    "furnishedfinder": "Open the listing → Message landlord (needs a Furnished Finder account)",
}


def compose(cfg: dict, listing: dict) -> tuple[str, str]:
    inq = cfg["inquiry"]
    sig = inq.get("your_name", "").strip()
    if inq.get("your_phone"):
        sig += f"\n{inq['your_phone']}"
    title = (listing.get("title") or "your listing").strip()
    fields = {
        "title": title[:90],
        "price_part": f", ${listing['price']:,}/mo" if listing.get("price") else "",
        "move_in": inq.get("move_in_text", "as soon as possible"),
        "signature": sig,
        "url": listing.get("url", ""),
    }
    return inq["subject"].format(**fields), inq["template"].format(**fields).strip() + "\n"


def should_ask(cfg: dict, listing: dict) -> bool:
    return listing.get("lease_class") in cfg["inquiry"].get("ask_when", ["long", "unknown"]) \
        and listing.get("status") != "dismissed" and listing.get("active", 1)


def queue_inquiry(con, cfg: dict, listing: dict) -> str | None:
    """Create the inquiry for a listing (once). Returns the message status or None."""
    if not should_ask(cfg, listing):
        return None
    if con.execute("SELECT 1 FROM messages WHERE listing_id=?", (listing["id"],)).fetchone():
        return None
    subject, body = compose(cfg, listing)
    email = listing.get("contact_email")
    if email:
        channel, status = "email", "queued"
    else:
        channel, status = listing["source"], "needs_action"
    con.execute("INSERT INTO messages (listing_id, channel, to_addr, subject, body, status, created) VALUES (?,?,?,?,?,?,?)",
                (listing["id"], channel, email, subject, body, status, db.now()))
    return status


def smtp_ready(cfg: dict) -> bool:
    e = cfg.get("email", {})
    return bool(e.get("username") and e.get("password") and "you@" not in e.get("username", ""))


def _send(cfg: dict, to: str, subject: str, body: str, html_body: str | None = None) -> None:
    e = cfg["email"]
    msg = EmailMessage()
    msg["From"] = e.get("from_addr") or e["username"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    with smtplib.SMTP(e["smtp_host"], int(e["smtp_port"]), timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(e["username"], e["password"])
        s.send_message(msg)


def send_message(con, cfg: dict, msg_id: int) -> tuple[bool, str]:
    m = con.execute("SELECT m.*, l.status AS lstatus FROM messages m JOIN listings l ON l.id=m.listing_id WHERE m.id=?",
                    (msg_id,)).fetchone()
    if not m:
        return False, "no such message"
    if not m["to_addr"]:
        return False, "no email address — send it on the site"
    if m["lstatus"] == "dismissed":
        con.execute("UPDATE messages SET status='skipped', error='listing dismissed' WHERE id=?", (msg_id,))
        return False, "listing dismissed"
    dup = con.execute("SELECT 1 FROM messages WHERE to_addr=? AND status='sent' AND id<>?", (m["to_addr"], msg_id)).fetchone()
    if dup:
        con.execute("UPDATE messages SET status='skipped', error='already emailed this address' WHERE id=?", (msg_id,))
        return False, "already emailed this address"
    if not smtp_ready(cfg):
        return False, "email not set up (see README: Gmail app password)"
    try:
        _send(cfg, m["to_addr"], m["subject"], m["body"])
    except Exception as ex:  # noqa: BLE001
        con.execute("UPDATE messages SET status='failed', error=? WHERE id=?", (str(ex)[:300], msg_id))
        return False, str(ex)
    con.execute("UPDATE messages SET status='sent', sent_at=?, error=NULL WHERE id=?", (db.now(), msg_id))
    return True, "sent"


def send_queued(con, cfg: dict) -> dict:
    res = {"sent": 0, "failed": 0, "skipped": 0}
    if not cfg["inquiry"].get("auto_email") or not smtp_ready(cfg):
        return res
    limit = int(cfg["inquiry"].get("max_auto_emails_per_run", 15))
    for m in db.rows(con, "SELECT id FROM messages WHERE status='queued' ORDER BY id LIMIT ?", limit):
        ok, why = send_message(con, cfg, m["id"])
        res["sent" if ok else ("skipped" if "already" in why or "dismissed" in why else "failed")] += 1
        con.commit()
    return res


def send_digest(cfg: dict, new_listings: list[dict], summary: dict, dashboard_url: str) -> bool:
    to = cfg.get("email", {}).get("digest_to")
    if not to or "you@" in to or not new_listings or not smtp_ready(cfg):
        return False
    lines, cards = [], []
    for l in sorted(new_listings, key=lambda x: x.get("price") or 99999):
        price = f"${l['price']:,}" if l.get("price") else "?"
        lines.append(f"{price}  {l.get('title')}  [{l['source']}, {l.get('city') or ''}]\n  {l['url']}")
        img = f'<img src="{html.escape(l["image"])}" width="120" style="border-radius:6px;margin-right:10px">' if l.get("image") else ""
        cards.append(
            f'<tr><td style="padding:6px 0;vertical-align:top">{img}</td><td style="padding:6px 0;vertical-align:top">'
            f'<b>{price}</b> · {html.escape(l.get("kind") or "")} · {html.escape(l.get("lease_label") or "")}<br>'
            f'<a href="{html.escape(l["url"])}">{html.escape(l.get("title") or "listing")}</a><br>'
            f'<span style="color:#666">{html.escape(l["source"])} · {html.escape(l.get("city") or "")}</span></td></tr>')
    body = f"{len(new_listings)} new listing(s). Triage them at {dashboard_url}\n\n" + "\n\n".join(lines)
    html_body = (f'<p><b>{len(new_listings)} new listing(s)</b> — <a href="{dashboard_url}">open the dashboard</a> '
                 f'to save, maybe or dismiss.</p><table>{"".join(cards)}</table>')
    _send(cfg, to, f"RentBot: {len(new_listings)} new SB listing(s)", body, html_body)
    return True
