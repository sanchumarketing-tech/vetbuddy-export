"""Today's Runo outgoing calls, shared by /api/runo and /api/rpc (not a URL itself: name starts with _)."""
import csv
import datetime as dt
import io
import os
import re
import time
import urllib.parse
import urllib.request

SHEET = os.environ.get("RUNO_LIVE_SHEET", "1j9fR1yC0LfF0HumZyMROhnvariuC2Wyn2Lyp0ms8RvA")
TAB = os.environ.get("RUNO_LIVE_TAB", "Live")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
_cache = {"at": 0.0, "day": None, "calls": {}, "rows": 0, "err": None}


def phone10(v):
    d = re.sub(r"\D", "", str(v or ""))
    return d[-10:] if len(d) >= 10 else ""


def load_today():
    now = time.time()
    today = dt.datetime.now(IST).date()
    if now - _cache["at"] < 60 and _cache["day"] == today:
        return _cache
    q = (f"select D,E,F,G,H,J where F='outgoing' and E >= datetime '{today:%Y-%m-%d} 00:00:00' "
         f"and E < datetime '{today + dt.timedelta(days=1):%Y-%m-%d} 00:00:00'")
    url = (f"https://docs.google.com/spreadsheets/d/{SHEET}/gviz/tq?tqx=out:csv&sheet={urllib.parse.quote(TAB)}"
           f"&tq={urllib.parse.quote(q)}")
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            text = r.read().decode("utf-8", "replace")
        calls = {}
        rows = list(csv.reader(io.StringIO(text)))
        for row in rows[1:]:
            if len(row) < 6:
                continue
            ph, start, _, tag, dur, caller = row[:6]
            p = phone10(ph)
            if not p:
                continue
            secs = int(float(dur or 0)) if re.fullmatch(r"\d+(\.\d+)?", dur or "") else 0
            calls.setdefault(p, []).append({
                "t": start[-8:-3] if len(start) >= 8 else start,     # HH:MM
                "by": caller.replace("Sanchu ", "").strip(),
                "secs": secs,
                "ok": secs > 0 and tag.lower() != "unanswered"})
        for v in calls.values():
            v.sort(key=lambda c: c["t"])
        _cache.update(at=now, day=today, calls=calls, rows=len(rows) - 1, err=None)
    except Exception as e:  # noqa: BLE001 - keep the last answer, say it is old
        _cache.update(err=f"Runo sheet not reachable: {e}")
        if _cache["day"] != today:
            _cache.update(day=today, calls={}, rows=0, at=now)
    return _cache
