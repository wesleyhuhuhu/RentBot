"""Sync tests against an in-memory stand-in for Supabase's REST API."""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

from rentbot import cloud as cloudmod, db, messaging
from rentbot.config import load

KEYS = {"rent_listings": "id", "rent_messages": "listing_id", "rent_state": "id"}


class FakeSupabase:
    def __init__(self):
        self.t = {k: {} for k in ("rent_listings", "rent_messages", "rent_state", "rent_runs", "rent_commands")}
        self.seq = 0

    def __call__(self, method, path, body=None, prefer=None):
        table, _, qs = path.partition("?")
        params = dict(p.split("=", 1) for p in qs.split("&") if p) if qs else {}
        rows = self.t[table]
        if method == "POST" and "on_conflict" in params:
            for r in body:
                k = r[params["on_conflict"]]
                cur = rows.get(k, {"status": "new", "notes": "", "status_updated": "2000-01-01T00:00:00+00:00",
                                   "updated_at": "2000-01-01T00:00:00+00:00"} if table != "rent_state" else {})
                rows[k] = {**cur, **r}
            return None
        if method == "POST":
            self.seq += 1
            rows[self.seq] = {"id": self.seq, **body, "done_at": None}
            return None
        if method == "GET":
            out = list(rows.values())
            for col in ("status_updated", "updated_at"):
                if col in params:
                    since = datetime.fromisoformat(unquote(params[col])[3:])
                    out = [r for r in out if datetime.fromisoformat(r[col].replace("Z", "+00:00")) > since]
            if params.get("done_at") == "is.null":
                out = [r for r in out if not r.get("done_at")]
            return [dict(r) for r in out]
        if method == "PATCH":
            ids = re.search(r"in\.\(([\d,]+)\)", unquote(params["id"])).group(1).split(",")
            for i in ids:
                rows[int(i)].update(body)
            return None
        raise AssertionError(path)


def iso(minutes=0):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def setup(tmp_path, monkeypatch):
    cfg = load()
    cfg["cloud"].update(supabase_url="https://x.supabase.co", service_key="sb_secret_test")
    cfg["email"].update(username="me@gmail.com", password="pw")
    sent = []
    monkeypatch.setattr(messaging, "_send", lambda c, to, subj, body, html=None: sent.append(to))
    con = db.connect(tmp_path / "t.db")
    cl = cloudmod.Cloud(cfg)
    fake = FakeSupabase()
    cl._req = fake
    return cfg, con, cl, fake, sent


def add(con, cfg, lid, email=None, lease="12 month lease"):
    from rentbot.run import apply_details
    db.upsert(con, {"id": lid, "source": lid.split(":")[0], "url": "https://x/" + lid, "title": "T " + lid, "price": 2000, "raw": {}})
    row = apply_details(con, cfg, db.rows(con, "SELECT * FROM listings WHERE id=?", lid)[0],
                        {"description": lease, "contact_email": email})
    messaging.queue_inquiry(con, cfg, row)
    con.commit()


def test_push_then_phone_dismiss(tmp_path, monkeypatch):
    cfg, con, cl, fake, sent = setup(tmp_path, monkeypatch)
    add(con, cfg, "facebook:1")
    cl.push_all_listings(con)
    cl.push_changes(con)
    assert fake.t["rent_listings"]["facebook:1"]["status"] == "new"
    assert fake.t["rent_messages"]["facebook:1"]["status"] == "needs_action"
    # Phone dismisses it.
    fake.t["rent_listings"]["facebook:1"].update(status="dismissed", status_updated=iso(1))
    cl.sync(con, cfg)
    assert db.rows(con, "SELECT status FROM listings")[0]["status"] == "dismissed"
    assert db.rows(con, "SELECT status FROM messages")[0]["status"] == "skipped"
    # ...and the skip goes back up.
    cl.sync(con, cfg)
    assert fake.t["rent_messages"]["facebook:1"]["status"] == "skipped"


def test_pc_change_goes_up_and_newer_wins(tmp_path, monkeypatch):
    cfg, con, cl, fake, sent = setup(tmp_path, monkeypatch)
    add(con, cfg, "craigslist:2")
    cl.push_all_listings(con)
    db.update(con, "craigslist:2", status="saved")
    con.commit()
    cl.sync(con, cfg)
    assert fake.t["rent_listings"]["craigslist:2"]["status"] == "saved"
    # An older phone edit must not overwrite the newer PC edit.
    fake.t["rent_listings"]["craigslist:2"].update(status="maybe", status_updated=iso(-30))
    cl.sync(con, cfg)
    assert db.rows(con, "SELECT status FROM listings")[0]["status"] == "saved"


def test_send_from_phone(tmp_path, monkeypatch):
    cfg, con, cl, fake, sent = setup(tmp_path, monkeypatch)
    add(con, cfg, "craigslist:3", email="abc@hous.craigslist.org")
    cl.push_all_listings(con)
    cl.push_changes(con)
    fake.t["rent_messages"]["craigslist:3"].update(status="send_requested", body="Edited on phone", updated_at=iso(1))
    out = cl.sync(con, cfg)
    assert out["sent"] == 1 and sent == ["abc@hous.craigslist.org"]
    assert db.rows(con, "SELECT body, status FROM messages")[0] == {"body": "Edited on phone", "status": "sent"}
    assert fake.t["rent_messages"]["craigslist:3"]["status"] == "sent"
    assert fake.t["rent_state"][1]["smtp"] is True


def test_send_request_without_email_fails_once(tmp_path, monkeypatch):
    cfg, con, cl, fake, sent = setup(tmp_path, monkeypatch)
    add(con, cfg, "zillow:4")
    cl.push_all_listings(con)
    cl.push_changes(con)
    fake.t["rent_messages"]["zillow:4"].update(status="send_requested", updated_at=iso(1))
    cl.sync(con, cfg)
    m = db.rows(con, "SELECT status, error FROM messages")[0]
    assert m["status"] == "failed" and "no email" in m["error"] and sent == []


def test_commands(tmp_path, monkeypatch):
    cfg, con, cl, fake, sent = setup(tmp_path, monkeypatch)
    fake("POST", "rent_commands", {"cmd": "run"})
    assert cl.take_commands() == ["run"]
    assert cl.take_commands() == []


def test_secret_key_headers(monkeypatch):
    cfg = load()
    cfg["cloud"].update(supabase_url="https://x.supabase.co", service_key="sb_secret_abc")
    captured = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return b"[]"

    def fake_open(req, timeout):
        captured.update(dict(req.header_items()))
        return R()
    monkeypatch.setattr(cloudmod.urllib.request, "urlopen", fake_open)
    cloudmod.Cloud(cfg)._req("GET", "rent_runs")
    assert captured["Apikey"] == "sb_secret_abc" and "Authorization" not in captured
