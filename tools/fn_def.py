#!/usr/bin/env python3
"""Read-only: format patterns of webhook start_time / lead_mobile (digits masked) + match rate to calldesk.calls."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
for q in ["select regexp_replace(body->>'start_time','\\d','9','g'), regexp_replace(body->>'lead_mobile','\\d','9','g'), count(*) from calldesk.cf_live_raw where kind='call' and received_at > now() - interval '1 day' group by 1,2 order by 3 desc limit 5",
          """with r as (select right(regexp_replace(body->>'lead_mobile','\\D','','g'),10) ph, left(body->>'start_time',19)::timestamp st from calldesk.cf_live_raw
                     where kind='call' and received_at >= date '2026-12-06' and received_at < date '2026-12-08' and body->>'start_time' ~ '^\\d{4}-\\d{2}-\\d{2}.\\d{2}:\\d{2}:\\d{2}')
             select count(*), count(*) filter (where exists (select 1 from r where r.ph = k.phone and r.st between k.call_at - interval '5 seconds' and k.call_at + interval '5 seconds')),
                    count(*) filter (where exists (select 1 from r where r.ph = k.phone and r.st between k.call_at + interval '5 hours 25 minutes' and k.call_at + interval '5 hours 35 minutes')),
                    count(*) filter (where exists (select 1 from r where r.ph = k.phone and r.st between k.call_at - interval '5 hours 35 minutes' and k.call_at - interval '5 hours 25 minutes'))
               from calldesk.calls k where k.source='Corefactor' and k.call_at >= date '2026-12-06' and k.call_at < date '2026-12-07'"""]:
    try:
        cur.execute(q)
        for r in cur.fetchall(): print("ROW", r)
    except Exception as e:
        con.rollback(); print("ERR", str(e).split("\n")[0])
