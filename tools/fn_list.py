#!/usr/bin/env python3
"""Read-only: functions whose name mentions live / sheet / today / dump, and recent Corefactor rows per day (counts only)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
cur.execute("""select n.nspname, p.proname, pg_get_function_identity_arguments(p.oid), p.prosecdef
                 from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                where n.nspname in ('public','calldesk','lab') and (p.proname ~* 'live|sheet|dump|today|cf_' ) order by 1,2""")
for r in cur.fetchall(): print("FN", " | ".join(str(x) for x in r))
cur.execute("select call_at::date, count(*), max(loaded_at) from calldesk.calls where source='Corefactor' and call_at >= now() - interval '3 days' group by 1 order by 1")
for r in cur.fetchall(): print("DAY", r)
