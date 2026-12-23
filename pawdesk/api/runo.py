"""POST /api/runo  {"phones": ["9876543210", ...]}  ->  today's Runo outgoing calls to those numbers.

Reads the "Live" tab of the RUNO Call Log Live Google Sheet (filled by Runo within a minute or two of
each call) through Google's sheet query link - only today's outgoing calls, about 10 KB - so the
database is not used for this. The answer is kept 60 seconds, so many open boards cost one read a minute.
Signed-in users only (PawDesk login).
"""
import datetime as dt
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(__file__))
from _runo import IST, calling, load_today, phone10  # noqa: E402
from _supabase import call_rpc, read_cookie, read_json, send  # noqa: E402

_mine = {}                   # (token, day) -> {phone: may this person see it}
_units = {}                  # token -> an agent's units
_seen_tokens = {}            # token -> (time checked, is a team lead) (saves a database call on every refresh)


def signed_in(token):
    """None = signed out, else True for a team lead, False for an agent."""
    t = _seen_tokens.get(token)
    if t and time.time() - t[0] < 600:
        return t[1]
    status, raw = call_rpc("lf_me", {}, token)
    if status != 200 or raw.strip() in (b"null", b""):
        return None
    me = json.loads(raw)
    lead = isinstance(me, dict) and me.get("role") == "lead"
    _units[token] = [str(u).upper() for u in (me.get("units") or [])] if isinstance(me, dict) else []
    _seen_tokens[token] = (time.time(), lead)
    return lead


def allowed(called, lead, token):
    """Today's called numbers this person may see: everything for a lead, their own units' clients for an agent."""
    if lead or not called:
        return called
    seen = _mine.setdefault((token, str(dt.date.today())), {})          # each number is asked for once a day
    new = [p for p in called if p not in seen]
    if new:
        status, raw = call_rpc("pd_visits", {"p_phones": new}, token)
        if status == 200:
            ok = json.loads(raw)
            seen.update({p: p in ok for p in new})
    return [p for p in called if seen.get(p)]


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        token = read_cookie(self)
        lead = signed_in(token) if token else None
        if lead is None:
            return send(self, 401, {"message": "signed out"})
        body = read_json(self, limit=200_000)
        if body.get("calling"):                      # Home: today's calls by Runo line, live (an agent sees their units only)
            units = None if lead or not _units.get(token) else set(_units[token])
            return send(self, 200, calling(units, hours=bool(lead)))
        phones = body.get("phones") or []
        c = load_today()
        if body.get("all"):
            phones = list(phones) + allowed(list(c["calls"]), lead, token)
        out = {p: c["calls"][p] for p in {phone10(x) for x in phones if x} if p in c["calls"]}
        send(self, 200, {"day": str(c["day"]), "checked": dt.datetime.fromtimestamp(c["at"], IST).strftime("%H:%M"),
                         "calls_today": c["rows"], "error": c["err"], "calls": out})
