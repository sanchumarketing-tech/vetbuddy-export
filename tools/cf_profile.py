#!/usr/bin/env python3
"""Read-only profile of Corefactor calls in calldesk.calls (counts only, no phones)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
Q = [
 ("range", "select min(call_at), max(call_at), count(*) from calldesk.calls where source='Corefactor'"),
 ("by direction/answered", "select direction, answered, count(*) from calldesk.calls where source='Corefactor' and call_at >= now() - interval '30 days' group by 1,2 order by 1,2"),
 ("agents (30d)", "select coalesce(agent,'(null)'), count(*), count(*) filter (where direction='in'), count(*) filter (where direction='out') from calldesk.calls where source='Corefactor' and call_at >= now() - interval '30 days' group by 1 order by 2 desc limit 40"),
 ("status values (30d)", "select direction, status, count(*) from calldesk.calls where source='Corefactor' and call_at >= now() - interval '30 days' group by 1,2 order by 3 desc limit 30"),
 ("lines (30d)", "select coalesce(line,'(null)'), count(*) from calldesk.calls where source='Corefactor' and call_at >= now() - interval '30 days' group by 1 order by 2 desc limit 15"),
 ("talk/duration filled", "select count(*), count(talk_s), count(duration_s), count(campaign), count(disposition) from calldesk.calls where source='Corefactor' and call_at >= now() - interval '30 days'"),
 ("per day (last 10)", "select call_at::date, count(*) from calldesk.calls where source='Corefactor' group by 1 order by 1 desc limit 10"),
]
con = vs.connect(); cur = con.cursor()
for t, q in Q:
    print("\n### " + t)
    try:
        cur.execute(q)
        for r in cur.fetchall(): print(" | ".join("" if v is None else str(v) for v in r))
    except Exception as e:
        con.rollback(); print("ERROR", str(e).split("\n")[0][:200])
