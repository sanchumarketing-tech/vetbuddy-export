#!/usr/bin/env python3
"""Read-only: today's live webhook calls per agent number (last 4 digits) and DID (last 4) - counts only."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
cur.execute("select jsonb_object_keys(body) k, count(*) from calldesk.cf_live_raw where received_at >= current_date group by 1 order by 1")
print("KEYS", [r[0] for r in cur.fetchall()])
cur.execute("""select right(regexp_replace(coalesce(agent,''),'\\D','','g'),4), direction, count(*), min(call_at)::time, max(call_at)::time
                 from calldesk.calls where source='Corefactor' and call_at >= current_date group by 1,2 order by 1,2""")
for r in cur.fetchall(): print("AG", r)
cur.execute("""select right(regexp_replace(coalesce(k.agent,''),'\\D','','g'),4), count(*) from calldesk.calls k
                where k.source='Corefactor' and k.call_at >= current_date - 1 and k.call_at < current_date group by 1 order by 1""")
for r in cur.fetchall(): print("Y", r)
