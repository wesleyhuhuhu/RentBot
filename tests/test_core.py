"""Offline tests for parsing, filtering, storage and inquiry queuing.  Run: python -m pytest tests"""
from datetime import date

from rentbot import db, messaging
from rentbot.config import load
from rentbot.run import apply_details, keep
from rentbot.sources import facebook, furnishedfinder, rentcom, zillow
from rentbot.text import area_check, classify_lease, detect_kind, parse_available, parse_price

CFG = load()
TODAY = date(2026, 12, 3)


def test_price():
    assert parse_price("$1,425+") == 1425
    assert parse_price("$2,500/month") == 2500
    assert parse_price("Free") is None
    assert parse_price("$4") is None
    assert parse_price(2325) == 2325


def test_lease_classes():
    cases = {
        "12 Month Lease": "long",
        "Lease terms: 12 months minimum": "long",
        "one-year lease required": "long",
        "Annual lease. No pets.": "long",
        "Lease Options 6, 12 Months": "six",
        "6 month lease, then month-to-month": "six",
        "Month to month OK": "short_ok",
        "short-term lease available": "short_ok",
        "Subleasing my room for winter and spring quarter": "short_ok",
        "Available Jan 1 through June 15": "short_ok",
        "Furnished monthly rental": "short_ok",
        "Lovely 1br near the beach, first and last plus deposit": "unknown",
        "1 month deposit, utilities included": "unknown",
        "11 Month Lease": "long",
        "Minimum stay of 30 days": "short_ok",
    }
    for text, want in cases.items():
        got = classify_lease(text)[0]
        assert got == want, f"{text!r}: got {got}, want {want}"


def test_available():
    assert parse_available("Available: Dec. 23", TODAY) == "2026-12-23"
    assert parse_available("Available Jan. 31, 2027", TODAY) == "2027-01-31"
    assert parse_available("available jan 1st!", TODAY) == "2027-01-01"
    assert parse_available("Move-in date: 2/1", TODAY) == "2027-02-01"
    assert parse_available("Available now", TODAY) == TODAY.isoformat()
    assert parse_available("Great light", TODAY) is None


def test_kind():
    assert detect_kind("Private room for rent in shared house") == "room"
    assert detect_kind("Sublet my studio Jan–June") == "sublet"
    assert detect_kind("Charming 1BR cottage") == "unit"
    assert detect_kind("x", hint="room") == "room"


def test_area():
    assert area_check(CFG, 34.4549, -119.7321) is True          # Santa Barbara
    assert area_check(CFG, 34.3989, -119.5185) is True          # Carpinteria
    assert area_check(CFG, 34.4133, -119.8610) is True          # Isla Vista
    assert area_check(CFG, 34.6114, -120.0799) is False         # Santa Ynez
    assert area_check(CFG, 34.2746, -119.2290) is False         # Ventura
    assert area_check(CFG, None, None, "Goleta, CA") is True
    assert area_check(CFG, None, None, "Ventura, CA") is False
    assert area_check(CFG, None, None, "La Mirada, CA") is None


def test_keep_filters():
    base = {"source": "facebook", "title": "Nice 1br", "require_area_match": True}
    assert keep({**base, "price": 2500, "city": "Santa Barbara, CA"}, CFG)[0]
    assert not keep({**base, "price": 3200, "city": "Santa Barbara, CA"}, CFG)[0]
    assert not keep({**base, "price": 1300, "city": "Reseda, CA"}, CFG)[0]
    assert not keep({**base, "price": None, "city": "Goleta, CA"}, CFG)[0]


def test_facebook_card():
    c = facebook._parse_card("$2,450\nCozy studio near downtown\n1 bed · 1 bath\nSanta Barbara, CA")
    assert c["price"] == 2450 and c["title"] == "Cozy studio near downtown" and c["city"] == "Santa Barbara, CA"


def test_furnishedfinder_card():
    c = furnishedfinder._parse("Fast responder\nRoom - House\nAmazing Room in Downtown SB Estate\nSanta Barbara, CA\n"
                               "Available: Dec. 04\n$1,695/month\n1 Bedroom\n1 shared bathroom")
    assert c["price"] == 1695 and c["kind_hint"] == "room" and c["title"] == "Amazing Room in Downtown SB Estate"
    assert c["available"].endswith("-12-04")


def test_zillow_and_rentcom_items():
    b = zillow.to_item({"zpid": "34.43--119.7", "detailUrl": "/apartments/x/1/", "isBuilding": True,
                        "units": [{"price": "$2,895+", "beds": "1"}, {"price": "$3,400", "beds": "2"}],
                        "latLong": {"latitude": 34.43, "longitude": -119.7}, "buildingName": "The Place"})
    assert b["price"] == 2895 and b["url"].startswith("https://www.zillow.com/")
    h = zillow.to_item({"zpid": 123, "detailUrl": "https://www.zillow.com/homedetails/123_zpid/", "unformattedPrice": 2700,
                        "beds": 1, "baths": 1, "address": "1 State St"})
    assert h["price"] == 2700 and h["id"] == "zillow:123"
    r = rentcom.to_item({"id": "lc1", "urlPathname": "/apartment/x-lc1", "name": "Hope Gardens", "priceRange": {"min": 2325},
                         "location": {"lat": 34.44, "lng": -119.74, "city": "Santa Barbara"}, "photos": [{"id": "abc"}],
                         "leasingTerms": ["12 months"]}, {"prices": {"low": 2325}})
    assert r["price"] == 2325 and r["image"].endswith("/abc") and "12 months" in r["lease_text"]


def test_store_details_and_inquiry(tmp_path):
    con = db.connect(tmp_path / "t.db")
    it = {"id": "craigslist:1", "source": "craigslist", "url": "https://x/1", "title": "Sunny 1BR", "price": 2400,
          "city": "Santa Barbara", "kind": "unit", "raw": {"pid": "1"}}
    assert db.upsert(con, it) is True
    assert db.upsert(con, it) is False
    row = db.rows(con, "SELECT * FROM listings WHERE id='craigslist:1'")[0]
    row = apply_details(con, CFG, row, {"description": "12 month lease. Available Jan 2.", "contact_email": "abc@hous.craigslist.org"})
    assert row["lease_class"] == "long" and row["contact_email"] == "abc@hous.craigslist.org"
    assert messaging.queue_inquiry(con, CFG, row) == "queued"
    assert messaging.queue_inquiry(con, CFG, row) is None          # only once per listing
    m = db.rows(con, "SELECT * FROM messages")[0]
    assert "4-month lease or month-to-month" in m["body"] and "$2,400/mo" in m["body"]

    fb = {"id": "facebook:9", "source": "facebook", "url": "https://fb/9", "title": "Studio", "price": 2000, "raw": {}}
    db.upsert(con, fb)
    row = apply_details(con, CFG, db.rows(con, "SELECT * FROM listings WHERE id='facebook:9'")[0], {"description": "Nice studio"})
    assert row["lease_class"] == "unknown"
    assert messaging.queue_inquiry(con, CFG, row) == "needs_action"

    ok = {"id": "craigslist:2", "source": "craigslist", "url": "https://x/2", "title": "Room", "price": 1200, "raw": {}}
    db.upsert(con, ok)
    row = apply_details(con, CFG, db.rows(con, "SELECT * FROM listings WHERE id='craigslist:2'")[0], {"description": "month to month"})
    assert messaging.queue_inquiry(con, CFG, row) is None          # already fits, no message

    late = {"id": "craigslist:3", "source": "craigslist", "url": "https://x/3", "title": "1BR", "price": 2000, "raw": {}}
    db.upsert(con, late)
    row = apply_details(con, CFG, db.rows(con, "SELECT * FROM listings WHERE id='craigslist:3'")[0], {"description": "Available March 1"})
    assert row["status"] == "dismissed"


def test_mark_missing(tmp_path):
    con = db.connect(tmp_path / "t.db")
    db.upsert(con, {"id": "zillow:1", "source": "zillow", "url": "u", "raw": {}})
    for _ in range(3):
        db.mark_missing(con, "zillow", set())
    assert db.rows(con, "SELECT active FROM listings")[0]["active"] == 0
    db.upsert(con, {"id": "zillow:1", "source": "zillow", "url": "u", "raw": {}})
    assert db.rows(con, "SELECT active FROM listings")[0]["active"] == 1
