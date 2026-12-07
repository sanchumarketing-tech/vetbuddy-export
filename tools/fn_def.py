#!/usr/bin/env python3
"""Read-only: definitions of cd_log and the agent-matching helpers (no data)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
cur.execute("""select p.oid::regprocedure::text, pg_get_functiondef(p.oid) from pg_proc p join pg_namespace n on n.oid=p.pronamespace
                where n.nspname in ('public','calldesk') and p.proname in ('cd_log','agent_of_call','call_agent','logged_calls','agent_match')""")
for name, src in cur.fetchall(): print("=====", name); print(src)
cur.execute("select count(*), count(*) filter (where cardinality(call_ids)>0) from calldesk.agents where deleted_at is null")
print("AGENTS", cur.fetchone())
