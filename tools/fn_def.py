#!/usr/bin/env python3
"""Read-only: is the 12:42 call (or anything from agent ...7873) anywhere in today's webhook rows? (no values printed)"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
for t, q in [
 ("raw rows containing the customer number", "select received_at, kind, saved, (select string_agg(k, ',') from jsonb_object_keys(body) k where body->>k like '%%8754553100%%') from calldesk.cf_live_raw where body::text like '%%8754553100%%' order by 1"),
 ("raw rows containing agent 8838347873", "select count(*), min(received_at), max(received_at), (select string_agg(distinct k, ',') from calldesk.cf_live_raw r2, jsonb_object_keys(r2.body) k where r2.body->>k like '%%8838347873%%') from calldesk.cf_live_raw where body::text like '%%8838347873%%'"),
 ("raw rows today with empty / odd lead_mobile", "select coalesce(nullif(body->>'lead_mobile',''),'(empty)') = '(empty)', count(*) from calldesk.cf_live_raw where received_at >= current_date group by 1"),
 ("all raw kinds ever today incl unsaved", "select kind, saved, count(*) from calldesk.cf_live_raw where received_at >= current_date - 2 group by 1,2"),
 ("calls table rows with agent ...7873 any day", "select call_at::date, count(*) from calldesk.calls where agent like '%%8838347873%%' group by 1 order by 1 desc limit 5"),
]:
    print("\n###", t)
    try:
        cur.execute(q)
        for r in cur.fetchall(): print(r)
    except Exception as e:
        con.rollback(); print("ERR", str(e).split("\n")[0])
