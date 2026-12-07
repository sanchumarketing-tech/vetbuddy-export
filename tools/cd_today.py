#!/usr/bin/env python3
"""Read-only: today's Call Desk list per agent + whether rebalance_today exists (counts only)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
cur.execute("select calldesk.today()"); print("today", cur.fetchone()[0])
cur.execute("select proname from pg_proc where proname in ('rebalance_today','build_list','balance_lists') order by 1"); print("fns", [r[0] for r in cur.fetchall()])
cur.execute("""select a.id, a.name, a.created_at::date, a.daily_target, coalesce(a.department,''), array_to_string(a.units, ','), count(q.id),
                      count(q.id) filter (where q.outcome is not null or q.called_at is not null)
                 from calldesk.agents a left join calldesk.queue q on q.agent_id = a.id and q.list_date = calldesk.today()
                where a.active and a.role = 'agent' and a.deleted_at is null group by 1,2,3,4,5,6 order by 3 desc, 7""")
for r in cur.fetchall(): print(" | ".join(str(x) for x in r))
