-- =====================================================================
-- 74  PawDesk: date range on Home and notes filter on the lists, for team leads (21 Dec 2026)
--   paw.daily          one row per day and unit (bills, revenue, clients, appointments, calls, came back), from 1 Jan 2024.
--                      Filled below once; after that the morning job updates the last 45 days (lab_tracker_load.py).
--   pd_overview(from, to)   Home for any dates + the period before it + a day-by-day chart + what the notes say.
--                      Only team leads can choose dates; everyone else gets the last day.
--   pd_list            same as before + filter on the last note (outcome, note dates).
--   No bills, calls or notes are changed. Run once in pgAdmin on the Supabase database (F5). Safe to run again.
-- =====================================================================
begin;
set local statement_timeout = '15min';
set local client_min_messages = warning;

create table if not exists paw.daily (
  day date not null, unit text not null,          -- unit '*' = Runo calls of the whole hospital
  bills int not null default 0, revenue numeric not null default 0, new_clients int not null default 0, repeat_clients int not null default 0,
  appts int not null default 0, came int not null default 0, noshow int not null default 0, cancelled int not null default 0,
  called int not null default 0, back int not null default 0, runo int not null default 0, runo_answered int not null default 0,
  primary key (day, unit)
);
revoke all on paw.daily from public, anon, authenticated;

create or replace function paw.daily_refresh(p_from date default null) returns int
language plpgsql volatile security definer set search_path = paw, lab, calldesk, public as $$
declare t date := (now() at time zone 'Asia/Kolkata')::date; f date := coalesce(p_from, t - 45); n int;
begin
  drop table if exists _ds, _df, _dd;
  create temp table _ds on commit drop as
  select sale_date d, upper(trim(sales_unit)) unit, invoice_no, calldesk.norm_phone(client_phone) phone, amount
    from vetbuddy.sales where sale_date >= f and sale_date < t and nullif(trim(sales_unit), '') is not null;
  analyze _ds;
  create temp table _df on commit drop as            -- first day of each number inside the window, and whether it came before
  select x.phone, x.d, exists (select 1 from vetbuddy.sales o where calldesk.norm_phone(o.client_phone) = x.phone and o.sale_date < f) old
    from (select phone, min(d) d from _ds where phone is not null group by phone) x;
  create temp table _dd on commit drop as
  select d as day, unit, sum(bills)::int bills, sum(revenue) revenue, sum(nw)::int nw, sum(rp)::int rp, sum(appts)::int appts, sum(came)::int came,
         sum(noshow)::int noshow, sum(cancelled)::int cancelled, sum(called)::int called, sum(back)::int back, sum(runo)::int runo, sum(ans)::int ans
    from (
      select d, unit, count(distinct invoice_no) bills, coalesce(sum(amount), 0) revenue, 0 nw, 0 rp, 0 appts, 0 came, 0 noshow, 0 cancelled, 0 called, 0 back, 0 runo, 0 ans
        from _ds group by d, unit
      union all
      select c.d, c.unit, 0, 0, count(*) filter (where not k.old and k.d = c.d), count(*) filter (where k.old or k.d < c.d), 0, 0, 0, 0, 0, 0, 0, 0
        from (select d, phone, min(unit) unit from _ds where phone is not null group by d, phone) c join _df k using (phone) group by c.d, c.unit
      union all
      select appt_date, upper(trim(clinic)), 0, 0, 0, 0, count(*), count(*) filter (where status ~* 'check ?out|complete'), count(*) filter (where status ~* 'no.?show'),
             count(*) filter (where status ~* 'cancel'), 0, 0, 0, 0
        from calldesk.appointments where appt_date >= f and appt_date < t and nullif(trim(clinic), '') is not null group by 1, 2
      union all
      select q.d, l.unit, 0, 0, 0, 0, 0, 0, 0, 0, count(distinct l.phone), 0, 0, 0
        from (select distinct phone, call_at::date d from calldesk.calls where source = 'Runo' and direction = 'out' and call_at >= f and call_at < t) q
        join (select unit, phone, added_on a, closed_on z from paw.items union all select unit, phone, first_report, null from lab.board) l
          on l.phone = q.phone and l.a <= q.d and (l.z is null or l.z >= q.d)
       where l.unit is not null group by 1, 2
      union all
      select d, unit, 0, 0, 0, 0, 0, 0, 0, 0, 0, count(distinct phone), 0, 0
        from (select visit_date d, unit, phone from paw.items where state = 'closed' and closed_why = 'came' and visit_date >= f and visit_date < t
              union select visit_date, unit, coalesce(phone, vb_key) from lab.done where visit_date >= f and visit_date < t) b where unit is not null group by 1, 2
      union all
      select call_at::date, '*', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, count(*), count(*) filter (where answered)
        from calldesk.calls where source = 'Runo' and direction = 'out' and call_at >= f and call_at < t group by 1) x
   group by d, unit;
  -- a pet that came back leaves the lists, so "called" may only go up when a day is counted again
  insert into paw.daily as p
  select x.day, x.unit, x.bills, x.revenue, x.nw, x.rp, x.appts, x.came, x.noshow, x.cancelled, x.called, x.back, x.runo, x.ans from _dd x
  on conflict (day, unit) do update set bills = excluded.bills, revenue = excluded.revenue, new_clients = excluded.new_clients, repeat_clients = excluded.repeat_clients,
     appts = greatest(p.appts, excluded.appts), came = greatest(p.came, excluded.came), noshow = excluded.noshow, cancelled = excluded.cancelled,
     called = greatest(p.called, excluded.called), back = greatest(p.back, excluded.back), runo = excluded.runo, runo_answered = excluded.runo_answered;
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function paw.daily_refresh(date) from public, anon, authenticated;
grant execute on function paw.daily_refresh(date) to vb_loader;

create or replace function public.pd_overview(p_from date default null, p_to date default null) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date; last_day date; f date; e date; pf date; pe date; cf date; g text;
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  us := paw.units_of(a);
  select max(day) into last_day from paw.daily where bills > 0 and day < t;
  e := last_day; f := last_day;
  if a.role = 'lead' and (p_from is not null or p_to is not null) then
    f := greatest(coalesce(p_from, p_to), date '2024-01-01'); e := least(coalesce(p_to, p_from), last_day);
    if f > e then f := e; end if;
  end if;
  if f = e then pf := f - 7; pe := pf; else pe := f - 1; pf := pe - (e - f); end if;       -- one day: same day last week; a range: the days just before it
  cf := case when e - f < 6 then e - 13 else f end;                                         -- the chart never shows fewer than two weeks for a short choice
  g := case when e - cf > 370 then 'month' when e - cf > 62 then 'week' else 'day' end;
  return (with d as materialized (select * from paw.daily where day between least(pf, cf) and e and unit <> '*' and (us is null or unit = any (us)))
    select jsonb_build_object(
      'today', t, 'day', last_day, 'from', f, 'to', e, 'prev_from', pf, 'prev_to', pe, 'has_prev', pf >= date '2024-01-01', 'grain', g,
      'me', jsonb_build_object('name', a.name, 'role', a.role, 'units', a.units),
      'units', coalesce((select jsonb_agg(to_jsonb(z) order by z.unit) from (
          select unit, sum(bills) filter (where day >= f) bills, round(coalesce(sum(revenue) filter (where day >= f), 0)) revenue,
                 round(coalesce(sum(revenue) filter (where day between pf and pe), 0)) last_week, sum(new_clients) filter (where day >= f) "new",
                 sum(repeat_clients) filter (where day >= f) "repeat", sum(appts) filter (where day >= f) appts, sum(came) filter (where day >= f) came,
                 sum(noshow) filter (where day >= f) noshow, sum(cancelled) filter (where day >= f) cancelled, sum(called) filter (where day >= f) called, sum(back) filter (where day >= f) back
            from d group by unit having count(*) filter (where day >= f) > 0) z), '[]'),
      'trend', coalesce((select jsonb_agg(to_jsonb(z) order by z.d) from (
          select greatest(date_trunc(g, day)::date, cf) d, round(sum(revenue)) revenue, sum(bills) bills, sum(new_clients) "new", sum(noshow) noshow, bool_or(day >= f) inside
            from d where day >= cf group by 1) z), '[]'),
      'calls', (select jsonb_build_object('n', coalesce(sum(runo), 0), 'answered', coalesce(sum(runo_answered), 0)) from paw.daily where unit = '*' and us is null and day between f and e),
      'notes', coalesce((select jsonb_agg(to_jsonb(z) order by z.n desc) from (
          select outcome, count(*) n, count(*) filter (where src = 'c') connect from (
            select 'c' src, outcome, unit, created_at from paw.notes
            union all select 'l', outcome, unit, created_at from lab.notes) y
           where (us is null or unit = any (us)) and (created_at at time zone 'Asia/Kolkata')::date between f and case when e = last_day then t else e end
           group by outcome) z), '[]'),
      'todo', jsonb_build_object(
          'lab', (select count(*) from lab.board where us is null or unit = any (us)),
          'connect', (select count(distinct phone) from paw.items where state = 'live' and (us is null or unit = any (us))),
          'dump', (select count(distinct phone) from paw.items where state = 'dump' and (us is null or unit = any (us))),
          'types', coalesce((select jsonb_object_agg(type, n) from (select type, count(distinct phone) n from paw.items
                       where state = 'live' and (us is null or unit = any (us)) group by type) z), '{}'))));
end $$;

drop function if exists public.pd_list(text, text, text, text, text, text, int, int, text[]);
create or replace function public.pd_list(p_state text default 'live', p_type text default null, p_unit text default null, p_bucket text default null,
                                          p_show text default 'all', p_q text default null, p_offset int default 0, p_limit int default 200,
                                          p_called text[] default '{}', p_note text default null,
                                          p_note_from date default null, p_note_to date default null) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date; res jsonb;
        q text := nullif(lower(trim(coalesce(p_q, ''))), '');
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  if p_state not in ('live', 'dump') then raise exception 'unknown list'; end if;
  us := paw.units_of(a);
  with i as materialized (
    select x.*, (x.calls_n > 0 or x.phone = any (p_called)) called from paw.items x
     where x.state = p_state and (us is null or x.unit = any (us))),
  s as materialized (select * from i where p_unit is null or unit = p_unit),
  -- one line per number, with every reason
  g as materialized (
    select phone, bool_or(called) called, max(score) score, min(due) filter (where due >= t) next_due, min(added_on) added_on, max(dumped_on) dumped_on,
           (array_agg(client_name order by id desc))[1] client_name, (array_agg(unit order by id desc))[1] unit,
           max(calls_n) calls_n, max(answered_n) answered_n, max(last_call_at) last_call_at, (array_agg(last_call_by order by last_call_at desc nulls last))[1] last_call_by,
           string_agg(distinct pet_name, ', ') pets,
           jsonb_agg(jsonb_build_object('type', type, 'pet', pet_name, 'reason', reason, 'due', due, 'bucket', bucket) order by due nulls last, id) reasons
      from s
     where (q is null or lower(concat_ws(' ', client_name, pet_name, phone)) like '%' || q || '%')
     group by phone
    having (p_type is null or bool_or(type = p_type and (p_bucket is null or bucket = p_bucket)))),
  n as materialized (select g.*, x.note, (g.phone is not null and x.cb <= t) cb_due from g
        left join lateral (select jsonb_build_object('outcome', outcome, 'callback_date', callback_date, 'note', note, 'by', agent_name, 'at', created_at) note,
                                  callback_date cb, outcome, (created_at at time zone 'Asia/Kolkata')::date noted
                             from paw.notes where phone = g.phone order by created_at desc limit 1) x on true
       -- the last note: none | any | one outcome, saved between two dates
       where (p_note is null or case p_note when 'none' then x.outcome is null when 'any' then x.outcome is not null else x.outcome = p_note end)
         and (p_note_from is null or x.noted >= p_note_from) and (p_note_to is null or x.noted <= p_note_to)),
  f as materialized (select * from n where case p_show when 'red' then not called when 'green' then called when 'cb' then coalesce(cb_due, false) else true end)
  select jsonb_build_object(
    'today', t, 'me', jsonb_build_object('name', a.name, 'role', a.role, 'units', a.units),
    'vetbuddy_to', (select result ->> 'vetbuddy_to' from paw.runs order by id desc limit 1),
    'refreshed_at', (select max(at) from paw.runs),
    'types', coalesce((select jsonb_object_agg(type, jsonb_build_object('n', c, 'called', k)) from (
                 select type, count(distinct phone) c, count(distinct phone) filter (where called) k from s group by type) z), '{}'),
    'buckets', coalesce((select jsonb_object_agg(bucket, c) from (select bucket, count(distinct phone) c from s where type = 'churned' group by bucket) z), '{}'),
    'units', coalesce((select jsonb_agg(jsonb_build_object('unit', unit, 'n', c, 'called', k) order by unit) from (
                 select unit, count(distinct phone) c, count(distinct phone) filter (where called) k from i where unit is not null group by unit) z), '[]'),
    'all', (select jsonb_build_object('n', count(distinct phone), 'called', count(distinct phone) filter (where called)) from s),
    'match', (select count(*) from n), 'match_called', (select count(*) from n where called), 'cb_due', (select count(*) from n where cb_due),
    'shown', (select count(*) from f),
    'rows', coalesce((select jsonb_agg(to_jsonb(z) - 'score' - 'cb_due' - 'rn' order by z.rn) from (
                 select f.*, row_number() over (order by called, coalesce(cb_due, false) desc, next_due nulls last, score desc, phone) rn,
                        (select to_char(min(ap.appt_date), 'YYYY-MM-DD') from calldesk.appointments ap where calldesk.norm_phone(ap.phone) = f.phone
                            and ap.appt_date between t and t + 30 and coalesce(ap.status, '') !~* 'cancel|no.?show') next_appt
                   from f order by rn offset greatest(p_offset, 0) limit least(greatest(p_limit, 1), 500)) z), '[]')) into res;
  return res;
end $$;

revoke all on function public.pd_overview(date, date), public.pd_list(text, text, text, text, text, text, int, int, text[], text, date, date) from public;
grant execute on function public.pd_overview(date, date), public.pd_list(text, text, text, text, text, text, int, int, text[], text, date, date) to anon, authenticated;   -- each one checks the login itself

select paw.daily_refresh('2024-01-01');
commit;
notify pgrst, 'reload schema';
select 'Done - refresh PawDesk' as result, min(day) as from_day, max(day) as to_day, count(*) as rows from paw.daily;
