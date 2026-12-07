#!/usr/bin/env python3
"""Read-only: Corefactor inbound profile + agent mapping coverage (counts only)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
AM = """left join (select ci.id, ca.name, ca.department from calldesk.agent_call_ids ci join calldesk.agents ca on ca.id = ci.agent_id where ca.deleted_at is null) am
 on am.id = (case when k.agent ~ '^\\+?[0-9 -]{10,}$' then right(regexp_replace(k.agent, '\\D', '', 'g'), 10) else lower(trim(k.agent)) end)"""
Q = [
 ("inbound status x agent known x line (30d)", f"select k.status, (k.agent is null or k.agent='UNKNOWN') unk, coalesce(k.line,'-'), count(*) from calldesk.calls k where source='Corefactor' and direction='in' and call_at >= now()-interval '30 days' group by 1,2,3 order by 4 desc limit 20"),
 ("mapping coverage (30d)", f"select coalesce(am.department,'(no dept)'), am.name is not null mapped, count(*), count(distinct k.agent) from calldesk.calls k {AM} where source='Corefactor' and call_at >= now()-interval '30 days' group by 1,2 order by 3 desc"),
 ("mapped agents (30d)", f"select am.name, coalesce(am.department,'-'), count(*), count(*) filter (where k.direction='in'), count(*) filter (where k.direction='out' and k.answered) from calldesk.calls k {AM} where source='Corefactor' and call_at >= now()-interval '30 days' and am.name is not null group by 1,2 order by 3 desc"),
 ("departments", "select name, sort, calls from calldesk.departments order by sort"),
 ("agents per dept", "select coalesce(department,'-'), count(*), count(*) filter (where cardinality(call_ids)>0) from calldesk.agents where deleted_at is null and active group by 1"),
 ("duration vs talk", "select count(*) filter (where duration_s<>talk_s), count(*) filter (where answered and duration_s=0) from calldesk.calls where source='Corefactor' and call_at >= now()-interval '30 days'"),
]
con = vs.connect(); cur = con.cursor()
for t, q in Q:
    print("\n### " + t)
    try:
        cur.execute(q)
        for r in cur.fetchall(): print(" | ".join("" if v is None else str(v) for v in r))
    except Exception as e:
        con.rollback(); print("ERROR", str(e).split("\n")[0][:200])
