-- =====================================================================
-- 81  PawDesk Home: Gofrugal pharmacy sales next to VetBuddy, and today's bookings (24 Dec 2026). Needs sql/80.
--   Revenue on Home becomes VetBuddy + Gofrugal pharmacy, with the split shown under it.
--   Pharmacy = vetbuddy.pharmacy_sales (loaded every night), before tax, returns taken off.
--   Also the appointments created today, so Home can count today's bookings from today's live calls.
--   Only the Home summary changes. Run once in pgAdmin on the Supabase database (F5). Takes seconds.
-- =====================================================================
do $$ begin
  if to_regclass('vetbuddy.pharmacy_sales') is null then raise exception 'vetbuddy.pharmacy_sales is missing'; end if;
end $$;

-- numbers on PawDesk's lists (Sanchu Connect, Dump, Lab Desk) called by Runo in [p1, p2], and the appointments booked after those calls
create or replace function paw.funnel(p1 date, p2 date, us text[], lead boolean) returns jsonb
language sql stable security definer set search_path = paw, lab, calldesk, public as $f$
  with lp as materialized (
      select phone, min(unit) unit from (
        select phone, unit from paw.items where added_on <= p2 and (state <> 'closed' or closed_on >= p1) and (lead or type <> 'churned')
        union all select phone, unit from lab.board where phone is not null
        union all select phone, unit from lab.done where phone is not null and visit_date >= p1) x
       where phone is not null and unit is not null and (us is null or unit = any (us)) group by phone),
    c as materialized (select k.phone, bool_or(k.answered) ok from calldesk.calls k join lp using (phone)
                        where k.source = 'Runo' and k.direction = 'out' and k.call_at >= p1 and k.call_at < p2 + 1 group by k.phone),
    ap as materialized (
      select lp.unit, x.status from calldesk.appointments x join lp on lp.phone = calldesk.norm_phone(x.phone)
       where x.created_at >= p1 and x.created_at < p2 + 1 and not paw.is_blr(x.clinic)
         and exists (select 1 from calldesk.calls z where z.phone = lp.phone and z.source = 'Runo' and z.direction = 'out'
                      and z.call_at between x.created_at - interval '2 days' and x.created_at + interval '30 minutes')),
    u as (select coalesce(a1.unit, a2.unit) unit, coalesce(a1.called, 0) called, coalesce(a1.answered, 0) answered, coalesce(a2.booked, 0) booked,
                 coalesce(a2.completed, 0) completed, coalesce(a2.noshow, 0) noshow, coalesce(a2.cancelled, 0) cancelled, coalesce(a2.upcoming, 0) upcoming from
      (select lp.unit, count(*) called, count(*) filter (where c.ok) answered from c join lp using (phone) group by lp.unit) a1
      full join (select unit, count(*) booked, count(*) filter (where status ~* 'check(ed)?[ -]?(in|out)|complete|arrived') completed,
                        count(*) filter (where status ~* 'no.?show') noshow, count(*) filter (where status ~* 'cancel') cancelled,
                        count(*) filter (where coalesce(status, '') !~* 'check(ed)?[ -]?(in|out)|complete|arrived|no.?show|cancel') upcoming
                   from ap group by unit) a2 using (unit))
  select jsonb_build_object('from', p1, 'to', p2, 'units', coalesce((select jsonb_agg(to_jsonb(u) order by u.called desc) from u), '[]'))
$f$;
revoke all on function paw.funnel(date, date, text[], boolean) from public, anon, authenticated;
create index if not exists appointments_created on calldesk.appointments (created_at);

create or replace function public.pd_overview(p_from date default null, p_to date default null) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date; last_day date; f date; e date; pf date; pe date; cf date; g text; rf date; re date;
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  us := paw.units_of(a);
  select max(day) into last_day from paw.daily where bills > 0 and day < t;
  e := last_day; f := last_day;
  if a.role = 'lead' and (p_from is not null or p_to is not null) then
    f := greatest(coalesce(p_from, p_to), date '2024-01-01'); e := least(coalesce(p_to, p_from), last_day);
    if f > e then f := e; end if;
  end if;
  rf := t - 1; re := t - 1;                                                                -- Runo calls: yesterday, or the lead's dates (today is read live)
  if a.role = 'lead' and (p_from is not null or p_to is not null) then
    rf := greatest(coalesce(p_from, p_to), date '2024-01-01'); re := least(coalesce(p_to, p_from), t - 1); if rf > re then rf := re; end if;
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
      -- Gofrugal pharmacy (sql/81): before tax, returns taken off, by the unit the sale counts for
      'pharmacy', (with ph as materialized (
            select sale_date d, upper(trim(sales_unit)) unit, kind, bill_no, coalesce(amount, 0) amount from vetbuddy.pharmacy_sales
             where sale_date between least(pf, cf) and e and nullif(trim(sales_unit), '') is not null and (us is null or upper(trim(sales_unit)) = any (us)))
        select jsonb_build_object(
          'to', (select max(sale_date) from vetbuddy.pharmacy_sales where sale_date <= e),
          'amount', (select round(coalesce(sum(amount), 0)) from ph where d between f and e),
          'bills', (select count(distinct (unit, bill_no)) from ph where d between f and e and kind = 'sale'),
          'last_week', (select round(coalesce(sum(amount), 0)) from ph where d between pf and pe),
          'units', coalesce((select jsonb_agg(to_jsonb(z) order by z.unit) from (
              select unit, round(coalesce(sum(amount) filter (where d between f and e), 0)) amount, count(distinct bill_no) filter (where d between f and e and kind = 'sale') bills,
                     round(coalesce(sum(amount) filter (where d between pf and pe), 0)) last_week from ph group by unit) z), '[]'),
          'trend', coalesce((select jsonb_agg(to_jsonb(z) order by z.d) from (
              select greatest(date_trunc(g, d)::date, cf) d, round(sum(amount)) amount from ph where d >= cf group by 1) z), '[]'))),
      'calls', (select jsonb_build_object('n', coalesce(sum(runo), 0), 'answered', coalesce(sum(runo_answered), 0)) from paw.daily where unit = '*' and us is null and day between f and e),
      'notes', coalesce((select jsonb_agg(to_jsonb(z) order by z.n desc) from (
          select outcome, count(*) n, count(*) filter (where src = 'c') connect from (
            select 'c' src, outcome, unit, created_at from paw.notes
            union all select 'l', outcome, unit, created_at from lab.notes) y
           where (us is null or unit = any (us)) and (created_at at time zone 'Asia/Kolkata')::date between f and case when e = last_day then t else e end
           group by outcome) z), '[]'),
      'runo', (with c as materialized (
            select x.agent line, paw.runo_unit(x.agent) unit, x.call_at, x.phone, x.direction, x.answered, coalesce(x.duration_s, 0) secs
              from calldesk.calls x where x.source = 'Runo' and x.call_at >= rf and x.call_at < re + 1),
          m as materialized (select * from c where us is null or unit = any (us)),
          o as (select m.*, not exists (select 1 from c z where z.phone = m.phone and z.call_at > m.call_at and z.call_at::date = m.call_at::date
                                         and (z.direction = 'out' or z.answered)) open from m where direction = 'in' and not answered)
        select jsonb_build_object('from', rf, 'to', re,
          'lines', coalesce((select jsonb_agg(to_jsonb(z) order by z.unit, z.line) from (
              select line, unit, count(*) filter (where direction = 'out') "out", count(*) filter (where direction = 'out' and answered) ok,
                     count(distinct phone) filter (where direction = 'out') nums, coalesce(sum(secs) filter (where direction = 'out' and answered), 0) talk,
                     count(*) filter (where direction = 'out' and answered and secs < 20) short,
                     to_char(min(call_at) filter (where direction = 'out'), 'HH24:MI') first, to_char(max(call_at) filter (where direction = 'out'), 'HH24:MI') last,
                     count(*) filter (where direction = 'in' and answered) inc, count(*) filter (where direction = 'in' and not answered) missed,
                     (select count(*) from o where o.line = m.line and o.open) missed_open
                from m where line is not null group by line, unit) z), '[]'),
          'hours', case when a.role = 'lead' then coalesce((select jsonb_agg(to_jsonb(z) order by z.h) from (
              select extract(hour from call_at)::int h, count(*) "out", count(*) filter (where answered) ok from m where direction = 'out' group by 1) z), '[]') end)),
      'appts_today', coalesce((select jsonb_agg(to_jsonb(z) order by z.n desc) from (
          select paw.unit_of_clinic(clinic) unit, count(*) n, count(*) filter (where status ~* 'check(ed)?[ -]?(in|out)|complete|arrived') came,
                 count(*) filter (where status ~* 'cancel') cancelled, count(*) filter (where status ~* 'no.?show') noshow,
                 count(*) filter (where coalesce(status, '') !~* 'check(ed)?[ -]?(in|out)|complete|arrived|cancel|no.?show') waiting,
                 count(*) filter (where paw.appt_kind(appt_type, complaint) = 'clinical' and coalesce(status, '') !~* 'cancel') clinical,
                 count(*) filter (where paw.appt_kind(appt_type, complaint) = 'nonclinical' and coalesce(status, '') !~* 'cancel') nonclinical,
                 count(*) filter (where paw.appt_kind(appt_type, complaint) = 'camp' and coalesce(status, '') !~* 'cancel') camp
            from calldesk.appointments where appt_date = t and nullif(trim(clinic), '') is not null and not paw.is_blr(clinic)
             and (us is null or paw.unit_of_clinic(clinic) = any (us)) group by 1) z), '[]'),
      'lab', coalesce((select jsonb_agg(to_jsonb(z) order by z.unit) from (
          select coalesce(b.unit, d.unit) unit, coalesce(b.waiting, 0) waiting, coalesce(b.never, 0) never, coalesce(d.back, 0) back from
            (select unit, count(*) waiting, count(*) filter (where coalesce(calls_before, 0) = 0) never from lab.board where us is null or unit = any (us) group by unit) b
            full join (select unit, count(*) back from lab.done where visit_date between rf and re and (us is null or unit = any (us)) group by unit) d using (unit)) z
          where unit is not null), '[]'),
      -- calls to numbers on PawDesk's own lists and the appointments they brought (sql/81): today, yesterday, since 21 Dec
      'funnel', jsonb_build_object('today', paw.funnel(t, t, us, a.role = 'lead'), 'yesterday', paw.funnel(t - 1, t - 1, us, a.role = 'lead'),
                                   'overall', paw.funnel(date '2026-12-21', t, us, a.role = 'lead'), 'since', date '2026-12-21'),
      'connect', (with k as materialized (select phone, bool_or(answered) ok from calldesk.calls where source = 'Runo' and direction = 'out' and call_at >= rf and call_at < re + 1 group by phone)
        select jsonb_build_object(
          'lists', coalesce((select jsonb_agg(to_jsonb(z)) from (select unit, type, n from paw.counts where state = 'live' and unit <> '*' and type <> '' and kind = '' and bucket = ''
                        and (us is null or unit = any (us)) and (a.role = 'lead' or type <> 'churned')) z), '[]'),
          'called', coalesce((select jsonb_agg(to_jsonb(z)) from (select i.unit, i.type, count(distinct i.phone) n, count(distinct i.phone) filter (where k.ok) ok
                        from paw.items i join k on k.phone = i.phone where (i.state <> 'closed' or i.closed_on > rf) and i.added_on <= re
                         and (us is null or i.unit = any (us)) and (a.role = 'lead' or i.type <> 'churned') group by 1, 2) z), '[]'),
          'booked', coalesce((select jsonb_agg(to_jsonb(z)) from (select i.unit, i.type, count(distinct i.phone) n from paw.items i join k on k.phone = i.phone
                        where (i.state <> 'closed' or i.closed_on > rf) and i.added_on <= re and (us is null or i.unit = any (us)) and (a.role = 'lead' or i.type <> 'churned')
                          and exists (select 1 from calldesk.appointments x where calldesk.norm_phone(x.phone) = i.phone and x.created_at >= rf and x.created_at < re + 1) group by 1, 2) z), '[]'),
          'back', coalesce((select jsonb_agg(to_jsonb(z)) from (select unit, type, count(distinct phone) n from paw.items
                        where state = 'closed' and closed_why = 'came' and visit_date between rf and re and (us is null or unit = any (us)) and (a.role = 'lead' or type <> 'churned') group by 1, 2) z), '[]'))),
      'todo', jsonb_build_object(
          'lab', (select count(*) from lab.board where us is null or unit = any (us)),
          'connect', (select count(distinct phone) from paw.items where state = 'live' and (us is null or unit = any (us)) and (a.role = 'lead' or type <> 'churned')),
          'dump', (select count(distinct phone) from paw.items where state = 'dump' and (us is null or unit = any (us))),
          'types', coalesce((select jsonb_object_agg(type, n) from (select type, count(distinct phone) n from paw.items
                       where state = 'live' and (us is null or unit = any (us)) and (a.role = 'lead' or type <> 'churned') group by type) z), '{}'))));
end $$;

revoke all on function public.pd_overview(date, date) from public;
grant execute on function public.pd_overview(date, date) to anon, authenticated;      -- it checks the login itself
notify pgrst, 'reload schema';
select 'Done - reload PawDesk' as result;
