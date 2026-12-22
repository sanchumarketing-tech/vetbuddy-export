#!/usr/bin/env python3
"""PawDesk diagnosis (22 Dec 2026): how long each website request takes in the live database, as a team lead and as a unit login.
Everything runs inside one transaction that is rolled back, so nothing is saved. The log prints timings and error messages only."""
import os
import time
import psycopg

con = psycopg.connect(os.environ["SUPABASE_DB_URL"], connect_timeout=60)
cur = con.cursor()
cur.execute("select rolname, rolconfig from pg_roles where rolname in ('anon', 'authenticated', 'authenticator')")
print("ROLE SETTINGS", cur.fetchall())
cur.execute("select current_setting('server_version'), (select count(*) from paw.items where state <> 'closed'), (select count(*) from paw.daily), (select count(*) from paw.counts)")
print("DB", cur.fetchone())
CALLS = ["lf_board()", "pd_overview()", "pd_overview('2026-12-01', '2026-12-20')", "pd_home()", "pd_day('small')", "pd_day('churned')", "pd_pulse()",
         "pd_list(p_type => 'vaccine')", "pd_list()"]
for who in ("lead", "agent"):
    cur.execute("select id from lab.agents where active and " + ("role = 'lead'" if who == "lead" else "role <> 'lead' and cardinality(units) > 0") + " order by id limit 1")
    row = cur.fetchone()
    if not row:
        continue
    cur.execute("insert into lab.sessions (token, agent_id, expires_at) values ('pawdesk-diagnosis', %s, now() + interval '10 minutes')", row)
    cur.execute("""select set_config('request.headers', '{"x-lf-token": "pawdesk-diagnosis"}', true)""")
    cur.execute("set local role anon")
    for c in CALLS:
        cur.execute("savepoint s")
        cur.execute("set local statement_timeout = '60s'")
        t = time.time()
        try:
            cur.execute("select length(" + c + "::text)")
            out = f"{cur.fetchone()[0]:,} characters"
        except Exception as e:  # noqa: BLE001
            out = "ERROR " + type(e).__name__ + ": " + str(e).splitlines()[0][:200]
            cur.execute("rollback to savepoint s")
        print(f"TIME {who:5} {c:45} {time.time() - t:6.2f}s  {out}", flush=True)
    cur.execute("reset role")
    cur.execute("delete from lab.sessions where token = 'pawdesk-diagnosis'")
con.rollback()
print("Rolled back: nothing saved.")
