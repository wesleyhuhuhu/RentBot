"""Two-way sync between the PC's SQLite database and Supabase (for the phone dashboard).

What goes where:
  PC  -> cloud : everything the bot finds (listings, inquiries, run summaries, a heartbeat)
  cloud -> PC  : what you do on the dashboard (Save/Maybe/Dismiss, notes, message edits,
                 "Send email", "Search now")
For the fields both sides can change (status, notes, messages) the most recent change wins.

Uses Supabase's REST API with the service key, which stays on your PC. No extra packages.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from . import db

log = logging.getLogger("rentbot.cloud")

LISTING_COLS = ["id", "source", "url", "title", "price", "price_text", "beds", "address", "city", "lat", "lng",
                "image", "kind", "lease_class", "lease_label", "available", "posted", "description",
                "contact_email", "phone", "first_seen", "last_seen", "active", "seller_joined"]
USER_COLS = ["status", "notes", "status_updated"]
MESSAGE_COLS = ["listing_id", "channel", "to_addr", "subject", "body", "status", "error", "created", "sent_at", "updated_at"]


class CloudError(Exception):
    pass


class Cloud:
    def __init__(self, cfg: dict):
        c = cfg.get("cloud", {})
        self.url = (c.get("supabase_url") or "").rstrip("/")
        self.key = c.get("service_key") or ""
        self.enabled = bool(self.url.startswith("http") and self.key)

    # ---------------------------------------------------------------- HTTP
    def _req(self, method: str, path: str, body=None, prefer: str | None = None):
        headers = {"apikey": self.key, "Content-Type": "application/json"}
        if not self.key.startswith("sb_"):  # legacy JWT service_role key also goes in Authorization
            headers["Authorization"] = f"Bearer {self.key}"
        if prefer:
            headers["Prefer"] = prefer
        data = json.dumps(body, default=str).encode() if body is not None else None
        req = urllib.request.Request(f"{self.url}/rest/v1/{path}", data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raise CloudError(f"{method} {path.split('?')[0]} -> HTTP {e.code}: {e.read()[:300]!r}") from None
        except urllib.error.URLError as e:
            raise CloudError(f"can't reach Supabase: {e.reason}") from None
        return json.loads(raw) if raw else None

    def _upsert(self, table: str, rows: list[dict], key: str) -> None:
        for i in range(0, len(rows), 100):
            self._req("POST", f"{table}?on_conflict={key}", rows[i:i + 100],
                      prefer="resolution=merge-duplicates,return=minimal")

    # ---------------------------------------------------------------- push
    def _listing_payload(self, r: dict, with_user: bool) -> dict:
        d = {k: r.get(k) for k in LISTING_COLS}
        d["description"] = (d["description"] or "")[:4000] or None
        if with_user:
            d["status"] = r.get("status") or "new"
            d["notes"] = r.get("notes") or ""
            d["status_updated"] = r.get("status_updated") or db.utc_now()
        return d

    def push_all_listings(self, con) -> int:
        """After a search: send every listing's scraped fields (never overwrites your status/notes)."""
        rows = db.rows(con, "SELECT * FROM listings")
        self._upsert("rent_listings", [self._listing_payload(r, False) for r in rows], "id")
        return len(rows)

    def push_changes(self, con) -> dict:
        """Send status/notes/message changes made on the PC since the last push."""
        since = db.get_state(con, "last_push", "")
        start = db.utc_now()
        lst = db.rows(con, "SELECT * FROM listings WHERE status_updated >= ?", since)
        if lst:
            self._upsert("rent_listings", [self._listing_payload(r, True) for r in lst], "id")
        msgs = db.rows(con, "SELECT * FROM messages WHERE updated_at >= ?", since)
        if msgs:
            missing = [m["listing_id"] for m in msgs]
            # The listing must exist in the cloud before its message (foreign key).
            have = db.rows(con, f"SELECT * FROM listings WHERE id IN ({','.join('?' * len(missing))})", *missing)
            self._upsert("rent_listings", [self._listing_payload(r, False) for r in have], "id")
            self._upsert("rent_messages", [{k: m.get(k) for k in MESSAGE_COLS} for m in msgs], "listing_id")
        db.set_state(con, "last_push", start)
        con.commit()
        return {"listings": len(lst), "messages": len(msgs)}

    def push_run(self, started: str, finished: str, summary: dict) -> None:
        self._req("POST", "rent_runs", {"started": started, "finished": finished, "summary": summary},
                  prefer="return=minimal")

    def heartbeat(self, running: bool, smtp: bool) -> None:
        self._upsert("rent_state", [{"id": 1, "running": running, "smtp": smtp, "updated_at": db.utc_now()}], "id")

    # ---------------------------------------------------------------- pull
    def pull_changes(self, con) -> dict:
        since = db.get_state(con, "last_pull")
        start = db.utc_now()
        flt = ""
        if since:  # 5-minute overlap absorbs clock differences; newer-wins makes repeats harmless
            t = datetime.fromisoformat(since.replace("Z", "+00:00")) - timedelta(minutes=5)
            flt = urllib.parse.quote(t.astimezone(timezone.utc).isoformat())
        q = f"&status_updated=gt.{flt}" if flt else ""
        n_l = n_m = 0
        for r in self._req("GET", f"rent_listings?select=id,status,notes,status_updated{q}") or []:
            remote_ts = db.norm_ts(r["status_updated"])
            loc = con.execute("SELECT status, notes, status_updated FROM listings WHERE id=?", (r["id"],)).fetchone()
            if loc is None or (loc["status_updated"] and loc["status_updated"] >= remote_ts):
                continue
            if loc["status"] == r["status"] and (loc["notes"] or "") == (r["notes"] or ""):
                continue
            con.execute("UPDATE listings SET status=?, notes=?, status_updated=? WHERE id=?",
                        (r["status"], r["notes"] or "", remote_ts, r["id"]))
            if r["status"] == "dismissed":  # don't message places you rejected on your phone
                con.execute("UPDATE messages SET status='skipped', error='listing dismissed' "
                            "WHERE listing_id=? AND status IN ('queued','needs_action','send_requested')", (r["id"],))
            n_l += 1
        q = f"&updated_at=gt.{flt}" if flt else ""
        for m in self._req("GET", f"rent_messages?select=listing_id,status,subject,body,sent_at,error,updated_at{q}") or []:
            remote_ts = db.norm_ts(m["updated_at"])
            loc = con.execute("SELECT status, subject, body, updated_at FROM messages WHERE listing_id=?",
                              (m["listing_id"],)).fetchone()
            if loc is None or (loc["updated_at"] and loc["updated_at"] >= remote_ts):
                continue
            if (loc["status"], loc["subject"], loc["body"]) == (m["status"], m["subject"], m["body"]):
                continue
            con.execute("UPDATE messages SET status=?, subject=?, body=?, sent_at=?, error=?, updated_at=? WHERE listing_id=?",
                        (m["status"], m["subject"], m["body"], m["sent_at"], m["error"], remote_ts, m["listing_id"]))
            n_m += 1
        db.set_state(con, "last_pull", start)
        con.commit()
        return {"listings": n_l, "messages": n_m}

    def take_commands(self) -> list[str]:
        rows = self._req("GET", "rent_commands?select=id,cmd&done_at=is.null&order=id") or []
        if rows:
            ids = ",".join(str(r["id"]) for r in rows)
            self._req("PATCH", f"rent_commands?id=in.({ids})", {"done_at": db.utc_now()}, prefer="return=minimal")
        return [r["cmd"] for r in rows]

    # ---------------------------------------------------------------- one cycle
    def sync(self, con, cfg: dict, running: bool = False) -> dict:
        from . import messaging
        out = {"pulled": self.pull_changes(con)}
        # "Send email" tapped on the phone: the PC sends it (your Gmail password never leaves the PC).
        sent = []
        for m in db.rows(con, "SELECT id FROM messages WHERE status='send_requested'"):
            ok, why = messaging.send_message(con, cfg, m["id"])
            if not ok:  # don't retry every minute; the dashboard shows the reason
                con.execute("UPDATE messages SET status='failed', error=? WHERE id=? AND status='send_requested'",
                            (why, m["id"]))
            sent.append(ok)
            con.commit()
        out["sent"] = sum(sent)
        out["pushed"] = self.push_changes(con)
        self.heartbeat(running, messaging.smtp_ready(cfg))
        return out
