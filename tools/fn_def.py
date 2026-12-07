#!/usr/bin/env python3
"""Read-only: keys of the Corefactor webhook body and how often calls.recording is filled (no values printed)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
for q in ["select k, count(*), count(*) filter (where b->>k ~ '^https?://') from (select body b from calldesk.cf_live_raw where kind='call' order by id desc limit 300) x, jsonb_object_keys(x.b) k group by 1 order by 1",
          "select call_at::date, count(*), count(recording), count(*) filter (where recording ~ 'callId=') from calldesk.calls where source='Corefactor' and call_at >= now() - interval '4 days' group by 1 order by 1",
          "select jsonb_typeof(body), left(md5(body::text),6) from calldesk.cf_live_raw where kind='call' order by id desc limit 1"]:
    try:
        cur.execute(q)
        for r in cur.fetchall(): print("ROW", r)
    except Exception as e:
        con.rollback(); print("ERR", str(e).split("\n")[0])
