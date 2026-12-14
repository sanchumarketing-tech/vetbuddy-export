#!/usr/bin/env python3
"""On demand (14 Dec 2026): which fields the Corefactor webhook sends (keys only, no values) and the direction values,
plus the distinct values of non-customer fields that may carry a campaign / IVR / DID name. Read-only."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vsql  # noqa: E402

con = vsql.connect(); cur = con.cursor()
cur.execute("select k, count(*) from calldesk.cf_live_raw, jsonb_object_keys(body) k where received_at > now() - interval '3 days' group by 1 order by 2 desc")
for r in cur.fetchall():
    print("KEY", r)
cur.execute("select direction, count(*) from calldesk.calls where source='Corefactor' and call_at > now() - interval '7 days' group by 1")
for r in cur.fetchall():
    print("DIR", r)
cur.execute("""select k, v, count(*) from calldesk.cf_live_raw, jsonb_each_text(body) e(k, v)
                where received_at > now() - interval '3 days'
                  and k ~* '(camp|ivr|did|dept|department|queue|group|skill|source|list|process|call_?type|direction|service|line|hunt)'
                  and k !~* '(mobile|phone|number|lead)' group by 1, 2 order by 1, 3 desc""")
for r in cur.fetchall():
    print("VAL", r[0], "|", str(r[1])[:60], "|", r[2])
