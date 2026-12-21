"""POST /api/runo  {"phones": ["9876543210", ...]}  ->  today's Runo outgoing calls to those numbers.

Reads the "Live" tab of the RUNO Call Log Live Google Sheet (filled by Runo within a minute or two of
each call) through Google's sheet query link - only today's outgoing calls, about 10 KB - so the
database is not used for this. The answer is kept 60 seconds, so many open boards cost one read a minute.
Signed-in users only (PawDesk login).
"""
import datetime as dt
import os
import sys
import time
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(__file__))
from _runo import IST, load_today, phone10  # noqa: E402
from _supabase import call_rpc, read_cookie, read_json, send  # noqa: E402

_seen_tokens = {}            # token -> time checked (saves a database call on every refresh)


def signed_in(token):
    t = _seen_tokens.get(token)
    if t and time.time() - t < 600:
        return True
    status, raw = call_rpc("lf_me", {}, token)
    ok = status == 200 and raw.strip() not in (b"null", b"")
    if ok:
        _seen_tokens[token] = time.time()
    return ok


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        token = read_cookie(self)
        if not token or not signed_in(token):
            return send(self, 401, {"message": "signed out"})
        phones = read_json(self, limit=200_000).get("phones") or []
        c = load_today()
        out = {p: c["calls"][p] for p in {phone10(x) for x in phones if x} if p in c["calls"]}
        send(self, 200, {"day": str(c["day"]), "checked": dt.datetime.fromtimestamp(c["at"], IST).strftime("%H:%M"),
                         "calls_today": c["rows"], "error": c["err"], "calls": out})
