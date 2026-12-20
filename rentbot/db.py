"""SQLite storage for listings, outgoing inquiries and run history."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .config import DATA

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id TEXT PRIMARY KEY,           -- "<source>:<source id>"
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT,
    price INTEGER,
    price_text TEXT,
    beds TEXT,
    address TEXT,
    city TEXT,
    lat REAL, lng REAL,
    image TEXT,
    kind TEXT,                     -- unit | room | sublet
    lease_class TEXT,              -- short_ok | six | long | unknown
    lease_label TEXT,
    available TEXT,                -- ISO date if stated
    posted TEXT,
    description TEXT,
    contact_email TEXT,
    phone TEXT,
    details_fetched INTEGER DEFAULT 0,
    status TEXT DEFAULT 'new',     -- new | saved | maybe | dismissed
    notes TEXT DEFAULT '',
    first_seen TEXT,
    last_seen TEXT,
    missed_runs INTEGER DEFAULT 0,
    active INTEGER DEFAULT 1,
    raw TEXT
);
CREATE INDEX IF NOT EXISTS ix_listings_status ON listings(status);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id TEXT NOT NULL,
    channel TEXT NOT NULL,         -- email | facebook | zillow | apartments | rentcom | craigslist | furnishedfinder
    to_addr TEXT,
    subject TEXT,
    body TEXT,
    status TEXT DEFAULT 'queued',  -- needs_action | queued | sent | skipped | failed
    error TEXT,
    created TEXT,
    sent_at TEXT,
    UNIQUE(listing_id)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started TEXT, finished TEXT, summary TEXT
);
CREATE TABLE IF NOT EXISTS sync_state (key TEXT PRIMARY KEY, value TEXT);
"""

# UTC timestamps in one fixed format ("2026-12-04T07:01:02.123Z") so strings compare correctly.
UTC_NOW_SQL = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"

# Sync bookkeeping: any change to the fields you edit stamps a time, unless the change
# itself carries a new stamp (i.e. it came from the cloud).
MIGRATIONS = [
    ("listings", "status_updated", "TEXT"),
    ("messages", "updated_at", "TEXT"),
    ("listings", "seller_joined", "TEXT"),   # Facebook: year the seller joined Facebook
]
TRIGGERS = f"""
CREATE TRIGGER IF NOT EXISTS listings_touch AFTER UPDATE OF status, notes ON listings
WHEN NEW.status_updated IS OLD.status_updated
BEGIN UPDATE listings SET status_updated = {UTC_NOW_SQL} WHERE id = NEW.id; END;
CREATE TRIGGER IF NOT EXISTS messages_touch AFTER UPDATE OF status, subject, body, sent_at, error ON messages
WHEN NEW.updated_at IS OLD.updated_at
BEGIN UPDATE messages SET updated_at = {UTC_NOW_SQL} WHERE id = NEW.id; END;
CREATE TRIGGER IF NOT EXISTS messages_stamp AFTER INSERT ON messages WHEN NEW.updated_at IS NULL
BEGIN UPDATE messages SET updated_at = {UTC_NOW_SQL} WHERE id = NEW.id; END;
"""

FIELDS = ["source", "url", "title", "price", "price_text", "beds", "address", "city", "lat", "lng",
          "image", "kind", "lease_class", "lease_label", "available", "posted", "description",
          "contact_email", "phone"]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect(path: Path | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(path or DATA / "rentbot.db", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    for table, col, typ in MIGRATIONS:
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    con.executescript(TRIGGERS)
    return con


def utc_now() -> str:
    from datetime import timezone
    d = datetime.now(timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


def norm_ts(s: str | None) -> str | None:
    """Any ISO timestamp (Supabase '+00:00', JS 'Z', with or without micros) -> fixed UTC format."""
    if not s:
        return None
    from datetime import timezone
    d = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


def get_state(con, key: str, default: str | None = None) -> str | None:
    r = con.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_state(con, key: str, value: str) -> None:
    con.execute("INSERT INTO sync_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))


def upsert(con: sqlite3.Connection, item: dict) -> bool:
    """Insert or refresh a listing. Returns True if it is new."""
    lid = item["id"]
    row = con.execute("SELECT id FROM listings WHERE id=?", (lid,)).fetchone()
    ts = now()
    if row is None:
        cols = ["id"] + FIELDS + ["first_seen", "last_seen", "raw"]
        vals = [lid] + [item.get(f) for f in FIELDS] + [ts, ts, json.dumps(item.get("raw"), default=str)[:20000]]
        con.execute(f"INSERT INTO listings ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        return True
    # Refresh fields the search page gives us; never wipe something we already know.
    sets, vals = [], []
    for f in ("url", "title", "price", "price_text", "beds", "address", "city", "lat", "lng", "image", "posted"):
        if item.get(f) not in (None, ""):
            sets.append(f"{f}=?")
            vals.append(item[f])
    sets += ["last_seen=?", "missed_runs=0", "active=1"]
    vals += [ts, lid]
    con.execute(f"UPDATE listings SET {','.join(sets)} WHERE id=?", vals)
    return False


def update(con: sqlite3.Connection, lid: str, **fields) -> None:
    if not fields:
        return
    keys = list(fields)
    con.execute(f"UPDATE listings SET {','.join(k + '=?' for k in keys)} WHERE id=?",
                [fields[k] for k in keys] + [lid])


def mark_missing(con: sqlite3.Connection, source: str, seen_ids: set[str]) -> int:
    """Listings a source no longer shows: after 3 missed successful runs, mark inactive."""
    rows = con.execute("SELECT id FROM listings WHERE source=? AND active=1", (source,)).fetchall()
    gone = 0
    for r in rows:
        if r["id"] not in seen_ids:
            con.execute("UPDATE listings SET missed_runs=missed_runs+1 WHERE id=?", (r["id"],))
            con.execute("UPDATE listings SET active=0 WHERE id=? AND missed_runs>=3", (r["id"],))
            gone += 1
    return gone


def rows(con, sql, *args) -> list[dict]:
    return [dict(r) for r in con.execute(sql, args).fetchall()]
