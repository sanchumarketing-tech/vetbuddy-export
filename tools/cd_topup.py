#!/usr/bin/env python3
"""Top up TODAY's Call Desk lists (new agent added): calldesk.rebalance_today(null, true). Rows already touched stay as they are.
Prints the summary and per-agent counts (no phone numbers)."""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
cur.execute("set statement_timeout = '10min'")
cur.execute("select calldesk.rebalance_today(null, true)")
r = cur.fetchone()[0]; con.commit()
print("RESULT", json.dumps(r if not isinstance(r, str) else json.loads(r))[:1500])
cur.execute("""select a.name, coalesce(a.department,''), array_to_string(a.units, ','), calldesk.is_off(a.id, calldesk.today()), count(q.id)
                 from calldesk.agents a left join calldesk.queue q on q.agent_id = a.id and q.list_date = calldesk.today()
                where a.active and a.role = 'agent' and a.deleted_at is null
                  and a.department in (select name from calldesk.departments where calls) group by 1,2,3,4 order by 5""")
for x in cur.fetchall(): print(" | ".join(str(v) for v in x))
