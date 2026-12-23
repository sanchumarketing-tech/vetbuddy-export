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


# ---- today's calling, live, for Home (23 Dec 2026): every call type, grouped by Runo line ----
_all = {"at": 0.0, "day": None, "rows": [], "err": None}


def runo_unit(line):
    """The unit of a Runo line, as paw.runo_unit() in the database."""
    p = (line or "").lower()
    rules = [(r"adyar.*(vow|wheel)", "CH VET ON WHEELS"), (r"coimbatore 2|(cbe|coimbatore).*(vow|wheel)", "CBE VET ON WHEELS"),
             (r"madurai.*(vow|wheel)", "MADURAI VET ON WHEELS"), (r"adyar|palavakkam", "ADYAR"), (r"anna ?nagar", "ANNA NAGAR"),
             (r"velachery", "VELACHERY"), (r"neelangarai", "NEELANGARAI"), (r"valasaravakkam|vadapalani", "VALASARAVAKKAM"),
             (r"madurai", "MADURAI"), (r"coimbatore|cbe", "COIMBATORE")]
    for rx, unit in rules:
        if re.search(rx, p):
            return unit
    return "OTHER"


def load_all_today():
    now = time.time()
    today = dt.datetime.now(IST).date()
    if now - _all["at"] < 60 and _all["day"] == today:
        return _all
    q = (f"select D,E,F,G,H,J where E >= datetime '{today:%Y-%m-%d} 00:00:00' "
         f"and E < datetime '{today + dt.timedelta(days=1):%Y-%m-%d} 00:00:00'")
    url = (f"https://docs.google.com/spreadsheets/d/{SHEET}/gviz/tq?tqx=out:csv&sheet={urllib.parse.quote(TAB)}"
           f"&tq={urllib.parse.quote(q)}")
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            text = r.read().decode("utf-8", "replace")
        rows = []
        for row in list(csv.reader(io.StringIO(text)))[1:]:
            if len(row) < 6:
                continue
            ph, start, kind, tag, dur, line = row[:6]
            secs = int(float(dur)) if re.fullmatch(r"\d+(\.\d+)?", dur or "") else 0
            kind = kind.strip().lower()
            out = kind == "outgoing"
            rows.append({"p": phone10(ph), "at": start[-8:] if len(start) >= 8 else start, "out": out,
                         "ok": secs > 0 and tag.strip().lower() != "unanswered" and kind != "missed", "secs": secs, "line": line.strip()})
        rows.sort(key=lambda c: c["at"])
        _all.update(at=now, day=today, rows=rows, err=None)
    except Exception as e:  # noqa: BLE001
        _all.update(err=f"Runo sheet not reachable: {e}")
        if _all["day"] != today:
            _all.update(day=today, rows=[], at=now)
    return _all


def calling(units=None, hours=True):
    """Today's calls by Runo line, worked out exactly as pd_overview's 'runo' part. units = None for everything."""
    c = load_all_today()
    rows = [r for r in c["rows"] if r["line"] and (units is None or runo_unit(r["line"]) in units)]
    every = c["rows"]
    lines = {}
    for i, r in enumerate(rows):
        x = lines.setdefault(r["line"], {"line": r["line"], "unit": runo_unit(r["line"]), "out": 0, "ok": 0, "nums": set(), "talk": 0, "short": 0,
                                         "first": None, "last": None, "inc": 0, "missed": 0, "missed_open": 0})
        if r["out"]:
            x["out"] += 1
            x["nums"].add(r["p"])
            x["first"] = x["first"] or r["at"][:5]
            x["last"] = r["at"][:5]
            if r["ok"]:
                x["ok"] += 1
                x["talk"] += r["secs"]
                x["short"] += r["secs"] < 20
        elif r["ok"]:
            x["inc"] += 1
        else:
            x["missed"] += 1      # a missed call nobody returned or picked up again later today
            x["missed_open"] += not any(z["p"] == r["p"] and z["at"] > r["at"] and (z["out"] or z["ok"]) for z in every)
    out = []
    for x in lines.values():
        x["nums"] = len(x["nums"])
        out.append(x)
    out.sort(key=lambda x: (x["unit"], x["line"]))
    hrs = {}
    for r in rows:
        if r["out"] and r["at"][:2].isdigit():
            h = hrs.setdefault(int(r["at"][:2]), {"h": int(r["at"][:2]), "out": 0, "ok": 0})
            h["out"] += 1
            h["ok"] += r["ok"]
    return {"day": str(c["day"]), "checked": dt.datetime.fromtimestamp(c["at"], IST).strftime("%H:%M"), "error": c["err"],
            "lines": out, "hours": sorted(hrs.values(), key=lambda h: h["h"]) if hours else None}
