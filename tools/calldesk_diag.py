#!/usr/bin/env python3
"""Read-only Call Desk diagnostics - counts only, no phone numbers (public repo)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402

Q = [
 ("Lab: pet 170367 / client 130676 in VetBuddy", """
   select 'by pet id' k, count(*), min(sale_date), max(sale_date), count(distinct client_id), bool_or(client_phone is not null and client_phone <> '') has_phone
     from vetbuddy.sales where substring(client_id from '\\(([^)]*)\\)') = '170367'
   union all
   select 'by client id', count(*), min(sale_date), max(sale_date), count(distinct client_id), bool_or(client_phone is not null and client_phone <> '')
     from vetbuddy.sales where client_id like '130676 %'
   union all
   select 'board rows without phone', count(*), min(last_report), max(last_report), null, null from lab.board where phone is null or phone = ''"""),
 ("Lab board doctors", "select count(*), count(doctor), count(distinct doctor) from lab.board"),
 ("Lab board doctors by unit", "select unit, count(*), count(doctor) from lab.board group by 1 order by 2 desc"),
 ("Reasons switched off (reason_off)", "select * from calldesk.reason_off order by 1"),
 ("Holidays", "select * from calldesk.holidays order by starts"),
 ("mv_pbi_pet columns", "select string_agg(attname, ', ' order by attnum) from pg_attribute where attrelid = 'vetbuddy.mv_pbi_pet'::regclass and attnum > 0"),
 ("Lab board tick tests", "select count(*), count(*) filter (where tests ~* 'tick|ehrlich|babes|anaplas|hepatozo|rickett|snap') from lab.board"),
 ("Lab reports pet id sample format", "select count(*), count(*) filter (where pet_id ~ '^[0-9]+$'), min(length(pet_id)), max(length(pet_id)) from lab.reports"),
 ("Guards (sql/57)", "select tgname, tgrelid::regclass, tgenabled from pg_trigger where tgname in ('queue_block_guard','followups_block_guard')"),
 ("Blocked numbers still on today's untouched list / follow-ups", """
   select (select count(*) from calldesk.queue q where q.list_date >= calldesk.today() and q.dialed_at is null and q.called_at is null
             and q.outcome is null and q.note is null and calldesk.is_blocked(q.phone)),
          (select count(*) from calldesk.followups f where calldesk.is_blocked(f.phone)),
          (select count(*) from calldesk.queue q where q.list_date = calldesk.today())"""),
 ("Today after rebuild: new (untouched) rows - fresh share", """
   select coalesce(a.name,'(none)'), count(*) filter (where not w) new_rows,
          count(*) filter (where not w and not rep) new_fresh,
          count(*) filter (where w) worked, count(*) filter (where w and rep) worked_repeat
     from (select q.*, (q.dialed_at is not null or q.called_at is not null or q.outcome is not null or q.note is not null) w,
                  exists (select 1 from calldesk.queue p where p.phone=q.phone and p.list_date between q.list_date-6 and q.list_date-1) rep
             from calldesk.queue q where q.list_date = calldesk.today()) q
     left join calldesk.agents a on a.id=q.agent_id group by 1 order by 2 desc"""),
 ("Rules 55 / 58 applied?", "select position('appt_reminder' in pg_get_functiondef('calldesk.build_list(date,boolean)'::regprocedure)) > 0 as r58, position('4 Dec 2026' in pg_get_functiondef('calldesk.build_list(date,boolean)'::regprocedure)) > 0, position('4 Dec 2026' in pg_get_functiondef('calldesk.balance_lists(date)'::regprocedure)) > 0"),
 ("PBI refreshed with history?", "select c.relname, c.reltuples::bigint, pg_size_pretty(pg_total_relation_size(c.oid)), s.last_autoanalyze, s.last_analyze, s.n_live_tup from pg_class c left join pg_stat_all_tables s on s.relid = c.oid where c.relnamespace = 'vetbuddy'::regnamespace and c.relkind = 'm' order by 1"),
 ("Indexes on vetbuddy.sales", "select indexname, indexdef from pg_indexes where schemaname='vetbuddy' and tablename='sales'"),
 ("Old rows now in sales", "select count(*), min(sale_date), max(sale_date) from vetbuddy.sales where sale_date < date '2025-12-20'"),
 ("Database state", "select current_setting('default_transaction_read_only'), current_setting('transaction_read_only'), pg_size_pretty(pg_database_size(current_database())), version()"),
 ("Tables (vetbuddy / calldesk / public) with rows", """
   select n.nspname||'.'||c.relname, c.reltuples::bigint, pg_size_pretty(pg_total_relation_size(c.oid))
     from pg_class c join pg_namespace n on n.oid=c.relnamespace
    where c.relkind in ('r','m','p') and n.nspname in ('vetbuddy','calldesk','public','lab') order by 1"""),
 ("Tables whose name looks like an old/master VetBuddy dump", """
   select n.nspname||'.'||c.relname, c.reltuples::bigint from pg_class c join pg_namespace n on n.oid=c.relnamespace
    where c.relkind in ('r','m') and (c.relname ilike '%master%' or c.relname ilike '%old%' or c.relname ilike '%2019%' or c.relname ilike '%hist%') order by 1"""),
 ("vetbuddy.sales date range", "select min(sale_date), max(sale_date), count(*), count(distinct right(regexp_replace(client_phone,'\\D','','g'),10)) from vetbuddy.sales"),
 ("Today's list: rows per agent and kind", """
   select coalesce(a.name,'(none)'), count(*),
          count(*) filter (where q.reasons->0->>'type' in ('carry','callback') or q.reasons::text ilike '%%carried%%' or q.reasons::text ilike '%%call back%%') carry_cb,
          count(*) filter (where exists (select 1 from calldesk.queue p where p.phone=q.phone and p.list_date between q.list_date-7 and q.list_date-1)) on_list_last_7d,
          count(*) filter (where exists (select 1 from calldesk.queue p where p.phone=q.phone and p.list_date between q.list_date-7 and q.list_date-1 and p.outcome is not null)) called_last_7d
     from calldesk.queue q left join calldesk.agents a on a.id=q.agent_id
    where q.list_date = calldesk.today() group by 1 order by 2 desc"""),
 ("Today's list: first reason type", """
   select q.reasons->0->>'type', count(*) from calldesk.queue q where q.list_date=calldesk.today() group by 1 order by 2 desc"""),
 ("Last 7 days: list rows vs distinct numbers", """
   select list_date, count(*), count(distinct phone),
          count(*) filter (where exists (select 1 from calldesk.queue p where p.phone=q.phone and p.list_date between q.list_date-7 and q.list_date-1)) repeat_7d
     from calldesk.queue q where list_date >= calldesk.today()-7 group by 1 order by 1"""),
 ("Repeat numbers today: reason types", """
   select q.reasons->0->>'type', count(*) from calldesk.queue q
    where q.list_date=calldesk.today() and exists (select 1 from calldesk.queue p where p.phone=q.phone and p.list_date between q.list_date-7 and q.list_date-1)
    group by 1 order by 2 desc"""),
 ("Follow-ups table", "select status, count(*) from calldesk.followups group by 1 order by 2 desc"),
]

def main():
    con = vs.connect(); cur = con.cursor()
    for title, q in Q:
        print("\n### " + title)
        try:
            cur.execute(q)
            for r in cur.fetchall():
                print(" | ".join("" if v is None else str(v) for v in r))
        except Exception as e:  # noqa: BLE001
            con.rollback(); print("ERROR", type(e).__name__, str(e).split("\n")[0][:200])
    con.close()

if __name__ == "__main__":
    main()
