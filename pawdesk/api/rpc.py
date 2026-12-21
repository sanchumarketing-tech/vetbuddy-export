"""POST /api/rpc  {"fn": "lf_board"}  ->  the Supabase function's answer (PawDesk board).

PawDesk has its own logins (lab.agents). The session token stays in the HttpOnly cookie and is passed
to Supabase as the header x-lf-token. Only the functions below can be called; each checks the login itself.
"""
import datetime as dt
import json
import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(__file__))
from _runo import IST, load_today  # noqa: E402
from _supabase import call_rpc, read_cookie, read_json, send, session_cookie  # noqa: E402

ALLOWED = {"lf_board", "lf_me", "lf_note_save", "lf_notes", "lf_agents", "lf_agent_save",
           "pd_home", "pd_overview", "pd_list", "pd_contact", "pd_note_save", "pd_day", "pd_pulse"}      # PawDesk: Home, Sanchu Connect, Dump (sql/72)


def backend_days(phones, token):
    """{phone: last day the backend team called, within 7 days} - empty until sql/73 is in the database."""
    status, raw = call_rpc("pd_backend", {"p_phones": phones}, token) if phones else (0, b"")
    return json.loads(raw) if status == 200 else {}


def visit_counts(phones, token):
    """{phone: how many days the client came} - empty until sql/76 is in the database."""
    phones = sorted({p for p in phones if p})
    status, raw = call_rpc("pd_visits", {"p_phones": phones}, token) if phones else (0, b"")
    return json.loads(raw) if status == 200 else {}


def hide_deceased(res):
    """Nothing about a deceased pet leaves the server: not its card, bills, vaccines, appointments or name (21 Dec 2026)."""
    dead = [p for p in res.get("pets") or [] if p.get("deceased")]
    if not dead:
        return
    alive = [p for p in res["pets"] if not p.get("deceased")]
    key = lambda n: (n or "").strip().lower()
    ids, names = {p["pet_id"] for p in dead}, {key(p.get("name")) for p in dead} - {key(p.get("name")) for p in alive} - {""}
    res["pets"] = alive
    res["vaccines"] = [v for v in res.get("vaccines") or [] if v.get("pet_id") not in ids]
    res["appointments"] = [a for a in res.get("appointments") or [] if key(a.get("pet")) not in names]
    res["reasons"] = [x for x in res.get("reasons") or [] if key(x.get("pet")) not in names]
    bills = []
    for b in res.get("bills") or []:
        pets = [n for n in (b.get("pets") or "").split(", ") if n]
        keep = [n for n in pets if key(n) not in names]
        if keep or not pets:                      # a bill for a deceased pet only is left out
            bills.append({**b, "pets": ", ".join(keep)})
    res["bills_n"] = max(len(bills), (res.get("bills_n") or 0) - (len(res.get("bills") or []) - len(bills)))
    res["bills"] = bills
    if alive:
        res["first"] = min(p["first"] for p in alive)
        res["last"] = max(p["last"] for p in alive)
        res["spend"] = sum(p.get("spend") or 0 for p in alive)


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        token = read_cookie(self)
        if not token:
            return send(self, 401, {"message": "signed out"})
        body = read_json(self)
        fn, args = body.get("fn"), body.get("args") or {}
        if fn not in ALLOWED or not isinstance(args, dict):
            return send(self, 400, {"message": "unknown request"})
        given = body.get("called")      # today's called numbers, as /api/runo gave them to the page: no wait for the Runo sheet
        given = [p for p in given if isinstance(p, str) and p.isdigit() and len(p) == 10][:5000] if isinstance(given, list) else None
        if fn == "pd_list":
            runo = load_today() if given is None else None
            args = {**args, "p_called": given if given is not None else list(runo["calls"])}
        status, raw = call_rpc(fn, args, token)
        if fn == "pd_list" and status == 200:
            res = json.loads(raw)
            rows = res.get("rows") or []
            if not res.get("has_backend"):          # before sql/77
                backend = backend_days([row["phone"] for row in rows], token)
                for row in rows:
                    row["backend"] = backend.get(row["phone"])
            if runo:
                for row in rows:
                    row["today"] = runo["calls"].get(row["phone"], [])
                res["runo"] = {"checked": dt.datetime.fromtimestamp(runo["at"], IST).strftime("%H:%M"), "error": runo["err"]}
            raw = json.dumps(res).encode()
        if fn == "lf_me" and status == 200 and raw.strip() in (b"null", b""):
            return send(self, 401, {"message": "signed out"}, cookie=session_cookie("", max_age=0))
        if status in (401, 403) or b"not allowed" in raw[:300]:
            # signed out - or a team-lead page asked by an agent: the page checks lf_me to tell which
            if fn in ("lf_board", "lf_me", "pd_home", "pd_overview", "pd_list", "pd_day", "pd_pulse"):
                return send(self, 401, {"message": "signed out"}, cookie=session_cookie("", max_age=0))
            return send(self, 403, {"message": "Only team leads can do this."})
        if fn == "lf_board" and status == 200:
            res = json.loads(raw)
            n = visit_counts([row.get("phone") for row in res.get("rows") or []], token)
            for row in res.get("rows") or []:
                row["visits"] = n.get(row.get("phone"))
            raw = json.dumps(res).encode()
        if fn == "pd_contact" and status == 200:      # backend (Corefactor) calls: the day only, no agent and no time
            res = json.loads(raw)
            res["backend"] = backend_days([res.get("phone")], token).get(res.get("phone"))
            for c in res.get("calls") or []:
                if c.get("source") == "Corefactor":
                    c.update(call_at=str(c["call_at"])[:10], by="Backend Team")
            hide_deceased(res)
            res["visits"] = visit_counts([res.get("phone")], token).get(res.get("phone"))
            raw = json.dumps(res).encode()
        send(self, status, raw)
