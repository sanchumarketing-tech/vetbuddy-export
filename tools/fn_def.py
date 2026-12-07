#!/usr/bin/env python3
"""Read-only: why a Call Desk 'called' row has no call log (counts / no phone printed)."""
import sys, hashlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
H = hashlib.md5(b"8754553100").hexdigest()
con = vs.connect(); cur = con.cursor()
Q = [
 ("calls for this phone today", "select source, left(call_key,12), call_at, direction, status, answered, agent from calldesk.calls where md5(phone)=%(h)s and call_at >= current_date - 1 order by call_at"),
 ("raw webhook rows for this phone", "select received_at, kind, saved, body->>'call_type', body->>'start_time', left(body->>'lead_mobile',3) from calldesk.cf_live_raw where right(regexp_replace(coalesce(body->>'lead_mobile',''),'\\D','','g'),10) = (select phone from calldesk.queue where md5(phone)=%(h)s limit 1) and received_at >= current_date - 1 order by 1"),
 ("queue row", "select list_date, called_at, attempted_at, connected_at, call_count, last_call from calldesk.queue where md5(phone)=%(h)s and list_date >= current_date - 1"),
 ("today Corefactor calls by key type/direction", "select left(call_key,5) k, direction, count(*) from calldesk.calls where source='Corefactor' and call_at >= current_date group by 1,2 order by 3 desc"),
 ("raw today by kind/saved/call_type", "select kind, saved, body->>'call_type', count(*), max(received_at) from calldesk.cf_live_raw where received_at >= current_date group by 1,2,3 order by 4 desc limit 12"),
 ("today queue marked vs logged", "select count(*) filter (where called_at is not null), count(*) filter (where called_at is not null and attempted_at is null) from calldesk.queue where list_date = calldesk.today()"),
]
for t, q in Q:
    print("\n###", t)
    try:
        cur.execute(q, {"h": H})
        for r in cur.fetchall(): print(" | ".join("" if v is None else str(v) for v in r))
    except Exception as e:
        con.rollback(); print("ERR", str(e).split("\n")[0])
