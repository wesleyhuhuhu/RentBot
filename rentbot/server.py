"""Local dashboard: python -m rentbot.server  ->  http://localhost:8765"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import db, messaging
from . import lock as runlock
from .cloud import Cloud
from .config import DATA, ROOT, load

STATIC = ROOT / "docs"   # same page GitHub Pages serves; without docs/config.js it talks to this server
log = logging.getLogger("rentbot.server")


def start_run() -> tuple[bool, str]:
    if runlock.running():
        return False, "a run is already in progress"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen([sys.executable, "-m", "rentbot.run"], cwd=ROOT, creationflags=flags,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True, "search started — results appear in a few minutes"


def cloud_loop(cfg: dict) -> None:
    """Every minute: pull phone-side changes, send emails you tapped, push PC-side changes."""
    cl = Cloud(cfg)
    every = int(cfg.get("cloud", {}).get("sync_seconds", 60))
    fails = 0
    while True:
        try:
            con = db.connect()
            try:
                for cmd in cl.take_commands():
                    if cmd == "run":
                        log.info("search requested from dashboard: %s", start_run()[1])
                cl.sync(con, cfg, running=runlock.running())
            finally:
                con.close()
            fails = 0
        except Exception as e:  # noqa: BLE001 — keep syncing through network blips
            fails += 1
            log.warning("cloud sync failed (%d): %s", fails, e)
        time.sleep(every * min(fails + 1, 10))
STATUSES = {"new", "saved", "maybe", "dismissed"}
LIST_COLS = ("id, source, url, title, price, price_text, beds, address, city, image, kind, lease_class, lease_label, "
             "available, posted, contact_email, phone, status, notes, first_seen, last_seen, active, details_fetched, seller_joined, "
             "substr(description, 1, 1500) AS description")


class Handler(BaseHTTPRequestHandler):
    cfg: dict = {}

    def log_message(self, *a):  # keep the console quiet
        pass

    # ---- helpers
    def _json(self, obj, code=200):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    # ---- routes
    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path in ("/", "/index.html"):
            body = (STATIC / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        con = db.connect()
        try:
            if u.path == "/api/listings":
                status = q.get("status", "new")
                if status not in STATUSES:
                    return self._json({"error": "bad status"}, 400)
                rows = db.rows(con, f"SELECT {LIST_COLS} FROM listings WHERE status=? "
                                    "ORDER BY active DESC, first_seen DESC", status)
                return self._json(rows)
            if u.path == "/api/counts":
                c = {s: 0 for s in STATUSES}
                for r in db.rows(con, "SELECT status, COUNT(*) n FROM listings GROUP BY status"):
                    c[r["status"]] = r["n"]
                m = {r["status"]: r["n"] for r in db.rows(con, "SELECT status, COUNT(*) n FROM messages GROUP BY status")}
                last = db.rows(con, "SELECT * FROM runs ORDER BY id DESC LIMIT 1")
                running = runlock.running()
                return self._json({"listings": c, "messages": m, "last_run": last[0] if last else None,
                                   "running": running, "smtp": messaging.smtp_ready(self.cfg)})
            if u.path == "/api/messages":
                rows = db.rows(con, """SELECT m.*, l.title, l.url, l.image, l.price, l.source, l.lease_label,
                                       l.status AS listing_status, l.phone FROM messages m
                                       JOIN listings l ON l.id = m.listing_id ORDER BY m.id DESC""")
                for r in rows:
                    r["hint"] = messaging.CHANNEL_HINT.get(r["channel"], "")
                return self._json(rows)
            if u.path == "/api/runs":
                return self._json(db.rows(con, "SELECT * FROM runs ORDER BY id DESC LIMIT 20"))
            self._json({"error": "not found"}, 404)
        finally:
            con.close()

    def do_POST(self):
        path = urlparse(self.path).path
        data = self._body()
        con = db.connect()
        try:
            if m := re.fullmatch(r"/api/listings/(.+)/status", path):
                lid, status = unquote(m.group(1)), data.get("status")
                if status not in STATUSES:
                    return self._json({"error": "bad status"}, 400)
                db.update(con, lid, status=status)
                if status == "dismissed":  # don't message places you've rejected
                    con.execute("UPDATE messages SET status='skipped', error='listing dismissed' "
                                "WHERE listing_id=? AND status IN ('queued','needs_action')", (lid,))
                else:  # un-dismissed (e.g. Undo): bring its inquiry back
                    con.execute("UPDATE messages SET status=CASE WHEN to_addr IS NULL THEN 'needs_action' ELSE 'queued' END, "
                                "error=NULL WHERE listing_id=? AND status='skipped' AND error='listing dismissed'", (lid,))
                con.commit()
                return self._json({"ok": True})
            if m := re.fullmatch(r"/api/listings/(.+)/notes", path):
                db.update(con, unquote(m.group(1)), notes=str(data.get("notes", ""))[:2000])
                con.commit()
                return self._json({"ok": True})
            if m := re.fullmatch(r"/api/messages/(\d+)/mark", path):
                st = data.get("status")
                if st not in ("sent", "skipped", "needs_action", "queued"):
                    return self._json({"error": "bad status"}, 400)
                con.execute("UPDATE messages SET status=?, sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END WHERE id=?",
                            (st, st, db.now(), int(m.group(1))))
                con.commit()
                return self._json({"ok": True})
            if m := re.fullmatch(r"/api/messages/(\d+)/edit", path):
                con.execute("UPDATE messages SET subject=?, body=? WHERE id=?",
                            (data.get("subject", ""), data.get("body", ""), int(m.group(1))))
                con.commit()
                return self._json({"ok": True})
            if m := re.fullmatch(r"/api/messages/(\d+)/send", path):
                ok, why = messaging.send_message(con, self.cfg, int(m.group(1)))
                con.commit()
                return self._json({"ok": ok, "message": why}, 200 if ok else 400)
            if path == "/api/run":
                ok, msg = start_run()
                return self._json({"ok": ok, "message": msg})
            self._json({"error": "not found"}, 404)
        finally:
            con.close()


def main() -> None:
    cfg = load()
    Handler.cfg = cfg
    d = cfg.get("dashboard", {})
    host, port = d.get("host", "127.0.0.1"), int(d.get("port", 8765))
    DATA.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(DATA / "rentbot.log", encoding="utf-8"), logging.StreamHandler()])
    if Cloud(cfg).enabled:
        threading.Thread(target=cloud_loop, args=(cfg,), daemon=True).start()
        print("Cloud sync on: phone dashboard at", cfg["cloud"].get("dashboard_url"))
    srv = ThreadingHTTPServer((host, port), Handler)
    print(f"RentBot dashboard: http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
