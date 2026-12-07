#!/usr/bin/env python3
"""Read-only: cf_live_raw flow (counts only) + sheet_feed setting present."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
for q in ["select received_at::date, kind, saved, count(*), max(id) from calldesk.cf_live_raw where received_at >= now() - interval '16 days' group by 1,2,3 order by 1,2,3",
          "select key, value ? 'token', jsonb_object_keys(value) from calldesk.settings where key = 'sheet_feed'",
          "select column_name from information_schema.columns where table_schema='calldesk' and table_name='cf_live_raw'"]:
    try:
        cur.execute(q)
        for r in cur.fetchall(): print("ROW", r)
    except Exception as e:
        con.rollback(); print("ERR", str(e).split("\n")[0])
