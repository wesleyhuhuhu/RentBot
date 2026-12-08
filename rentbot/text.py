"""Pure text helpers: prices, lease terms, availability, listing kind, area checks."""
from __future__ import annotations

import re
from datetime import date

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "a": 1}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

_N = r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_LEASE_CTX = r"(?:lease|minimum|min\b|term|commitment|contract|stay|rental agreement)"


def parse_price(s) -> int | None:
    """'$1,425+' -> 1425, '$2,500/mo' -> 2500, 'Free' -> None."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return int(s) or None
    m = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", str(s))
    if not m:
        m = re.fullmatch(r"\s*([\d,]{3,})\s*", str(s))
    if not m:
        return None
    try:
        v = int(float(m.group(1).replace(",", "")))
    except ValueError:
        return None
    return v if v >= 100 else None  # "$1" / "$4" placeholder prices are junk


def _num(tok: str) -> int | None:
    tok = tok.lower()
    if tok.isdigit():
        return int(tok)
    return NUM_WORDS.get(tok)


def lease_months(text: str) -> list[int]:
    """All lease lengths (in months) the text states."""
    t = text.lower()
    found: list[int] = []
    # "12 month lease", "12-mo lease", "6+ month minimum", "11 Month Lease"
    for m in re.finditer(_N + r"\s*\+?\s*[- ]?\s*(?:months?|mos?\.?)\s*[- ]?\s*" + _LEASE_CTX, t):
        n = _num(m.group(1))
        if n and 1 <= n <= 36:
            found.append(n)
    # "lease term: 12 months", "minimum of 6 months", "lease length 12 mo"
    for m in re.finditer(r"(?:lease|minimum|min\.?|term)(?:\s+(?:term|length|period))?\s*(?:is|of|:|-)?\s*(?:a\s+)?"
                         + _N + r"\s*\+?\s*(?:months?|mos?\b)", t):
        n = _num(m.group(1))
        if n and 1 <= n <= 36:
            found.append(n)
    # Apartments.com style: "Lease Options 6, 9, 12 Months" / "Lease Terms: 3 - 12 months"
    for m in re.finditer(r"lease\s+(?:options?|terms?|lengths?)\s*:?\s*((?:\d{1,2}\s*(?:,|-|–|to|or|and|&)?\s*)+)\s*months?", t):
        found += [int(x) for x in re.findall(r"\d{1,2}", m.group(1)) if 1 <= int(x) <= 36]
    # "1 year lease", "one-year lease", "annual lease", "lease ... 1 year"
    for m in re.finditer(r"\b(1|one|a|2|two)\s*[- ]?\s*(?:year|yr)s?\s*[- ]?" + _LEASE_CTX, t):
        found.append(12 * (_num(m.group(1)) or 1))
    if re.search(r"\b(annual|yearly)\s+lease|lease\s+(?:term\s+)?(?:is\s+|of\s+)?(?:1|one)\s*(?:year|yr)", t):
        found.append(12)
    return found


def classify_lease(text: str) -> tuple[str, str]:
    """Return (class, label). class is one of short_ok, six, long, unknown."""
    t = (text or "").lower()
    later_m2m = re.search(r"(then|after|convert|becomes?|thereafter|rolls? (over )?(in)?to)[^.\n]{0,40}"
                          r"month[\s-]*to[\s-]*month", t)
    if re.search(r"month[\s-]*to[\s-]*month|\bm2m\b|\bmtm\b", t) and not later_m2m:
        return "short_ok", "Month-to-month"
    if re.search(r"short[\s-]*term|mid[\s-]*term|flexible\s+(lease|term|length)|no\s+(long[\s-]*term\s+)?lease"
                 r"|furnished\s+monthly|monthly\s+furnished|travel(ing)?\s+nurse|"
                 r"minimum\s+(stay\s+)?(of\s+)?(30\s+days|1\s+month|one\s+month|[2-4]\s+months)", t):
        return "short_ok", "Short-term OK"
    end = re.search(r"(?:until|through|thru|till|ends?(?:\s+on)?|ending|lease\s+ends?)\s+"
                    r"(?:early\s+|mid[\s-]*|late\s+|the\s+end\s+of\s+)?(jan|feb|mar|apr|may|jun)[a-z]*\b", t)
    if re.search(r"sub[\s-]?(let|lease|leasing|letting)\b|take\s+over\s+(my|the|a|our)\s+lease|lease\s+(takeover|transfer)"
                 r"|winter\s+(and|&)\s+spring\s+quarter|(winter|spring)\s+quarter", t):
        return "short_ok", f"Sublet (ends {end.group(1).title()})" if end else "Sublet"
    if end:
        return "short_ok", f"Ends {end.group(1).title()}"
    months = lease_months(t)
    if months:
        n = min(months)
        if n <= 5:
            return "short_ok", f"{n}-mo lease"
        if n == 6:
            return "six", "6-mo lease"
        return "long", f"{n}-mo lease" if n != 12 else "12-mo lease"
    return "unknown", "Lease term not stated"


def parse_available(text: str, today: date | None = None) -> str | None:
    """Find an availability date. Returns ISO date or None."""
    today = today or date.today()
    t = (text or "").lower()
    lead = r"(?:avail(?:able|\.)?|move[\s-]*in(?:\s+date)?|start(?:ing)?\s+date)\s*(?:on|from|starting|beginning|date|as\s+of)?\s*:?\s*"
    if re.search(lead + r"(now|immediately|today|asap)", t):
        return today.isoformat()
    m = re.search(lead + r"([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s*(\d{4}))?", t)
    if m and m.group(1)[:3] in MONTHS:
        mon, day, yr = MONTHS[m.group(1)[:3]], int(m.group(2)), m.group(3)
        return _mkdate(mon, day, int(yr) if yr else None, today)
    m = re.search(lead + r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)
    if m:
        yr = m.group(3)
        if yr and len(yr) == 2:
            yr = "20" + yr
        return _mkdate(int(m.group(1)), int(m.group(2)), int(yr) if yr else None, today)
    return None


def _mkdate(mon: int, day: int, yr: int | None, today: date) -> str | None:
    if yr is None:
        yr = today.year
        if (mon, day) < (today.month, today.day) and today.month - mon > 2:
            yr += 1  # "Jan 1" seen in December means next year
    try:
        return date(yr, mon, day).isoformat()
    except ValueError:
        return None


def detect_kind(title: str, text: str = "", hint: str | None = None) -> str:
    if hint:
        return hint
    t = f"{title}\n{text[:600]}".lower()
    if re.search(r"sub[\s-]?(let|lease)", t):
        return "sublet"
    if re.search(r"\b(private|shared|master|furnished)?\s*(bed)?room\s+(for\s+rent|available|in\s+(a|an|our|my|shared)|w/)"
                 r"|roommate|housemate|\broom\s*-\s*(house|apartment)|\bshared\s+(house|home|apartment|bath)", t):
        return "room"
    return "unit"


def area_check(cfg: dict, lat=None, lng=None, *texts: str) -> bool | None:
    """True = inside the search area, False = outside, None = can't tell."""
    a = cfg["area"]
    if lat is not None and lng is not None:
        try:
            lat, lng = float(lat), float(lng)
            return a["south"] <= lat <= a["north"] and a["west"] <= lng <= a["east"]
        except (TypeError, ValueError):
            pass
    blob = " ".join(x for x in texts if x).lower()
    if not blob:
        return None
    if any(re.search(p, blob) for p in a["excluded"]):
        # "Santa Barbara" + "Ventura" in one blob: trust an allowed hit in the city field (texts[0]).
        first = (texts[0] or "").lower() if texts else ""
        return bool(first) and any(re.search(p, first) for p in a["allowed"])
    if any(re.search(p, blob) for p in a["allowed"]):
        return True
    return None


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?1[\s.-]?)?\(?\b([2-9]\d{2})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})\b")


def find_email(text: str) -> str | None:
    for m in EMAIL_RE.finditer(text or ""):
        e = m.group(0).rstrip(".")
        if not re.search(r"\.(png|jpe?g|gif|webp)$|example\.|noreply|no-reply|sentry", e, re.I):
            return e
    return None


def find_phone(text: str) -> str | None:
    m = PHONE_RE.search(text or "")
    return f"({m.group(1)}) {m.group(2)}-{m.group(3)}" if m else None
