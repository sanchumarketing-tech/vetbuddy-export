#!/usr/bin/env python3
"""Read-only: per agent number (last 4 digits) - calls by webhook (live) vs by the call-log export, last 5 days."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
cur.execute("""select right(regexp_replace(coalesce(agent,''),'\\D','','g'),4) a,
                      count(*) filter (where call_key like 'live:%%') live, count(*) filter (where call_key not like 'live:%%') export,
                      max(call_at) filter (where call_key like 'live:%%')::date last_live
                 from calldesk.calls where source='Corefactor' and call_at >= current_date - 5 and direction='out' group by 1 order by 2, 3 desc""")
for r in cur.fetchall(): print("AG", r)
cur.execute("select min(received_at), count(*) from calldesk.cf_live_raw")
print("RAW", cur.fetchone())
