-- =====================================================================
-- 76  PawDesk: each client on the right list, clinical / non-clinical split, whole-month lists (21 Dec 2026)
--   This one file replaces 74 and every 75: run only this one.
--   1. Churned = last visit 60+ days ago and not on No-show, Vaccine due, Birthday or Other pets. Each client is in ONE part, checked in this order:
--      high spender / vaccine overdue / multiple pets / grooming or boarding only (never clinical) / last visit clinical / last visit non-clinical.
--   1b. High spender = ANY invoice above Rs 15,000 at any time, or an average bill above Rs 10,000; last visit 7 to 59 days ago (older = in Churned).
--   2. Appointment no-show = the whole month, not rescheduled and no visit since. Split: clinical / non-clinical / camps and offers.
--   3. Vaccine due = the whole month, and the yearly date of the last vaccine: given in Dec 2022 and never since = due in Dec 2026, churned or not. Vaccines billed under other names (Nobivac ..., INJ Rabies ...) now count as given; kennel cough added.
--   4. Monday: clients CALLED last week who have not come go to the Dump. Not called yet = they stay.
--      No-show, vaccine, birthday and other pets also move to the Dump on the first morning of the next month.
--   5. Everything from 75: all churned clients since 2019, unit = latest visit (Palavakkam under Adyar with a label, Vadapalani under
--      Valasaravakkam, Nungambakkam under Anna Nagar, Koramangala / Whitefield out), no deceased pets, dates on Home, notes filter.
--   6. How many times each client came: paw.visits (separate days with a bill since 30 Jul 2019), on every list, the Lab Desk and the client page.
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

create table if not exists paw.old_unit (phone text primary key, clinic text not null, last_date date);
revoke all on paw.old_unit from public, anon, authenticated;
grant usage on schema paw to vb_loader;
grant select, insert, delete on paw.old_unit to vb_loader;
alter table paw.items add column if not exists kind text;           -- no-show: clinical | nonclinical | camp; churned: high | vaccine | multi | groomonly | clinical | nonclinical
alter table paw.items add column if not exists place text;          -- old clinic to mention, e.g. PALAVAKKAM (unit = ADYAR)

create or replace function paw.is_blr(p text) returns boolean language sql immutable as $$ select coalesce(p, '') ~* 'koramangala|whitefield|bangalore|bengaluru' $$;
create or replace function paw.unit_of_clinic(p text) returns text language sql immutable as $$
  select case when p ~* 'palavakkam' then 'ADYAR' when p ~* 'vadapalani' then 'VALASARAVAKKAM' when p ~* 'nungambakkam' then 'ANNA NAGAR' when p ~* 'anna nagar 2' then 'CH VET ON WHEELS' when p ~* 'coimbatore 2' then 'CBE VET ON WHEELS' else upper(trim(p)) end $$;

create table if not exists paw.visits (phone text primary key, visits int not null, first_visit date, last_visit date);
revoke all on paw.visits from public, anon, authenticated;

create or replace function paw.appt_kind(p text) returns text language sql immutable as $$          -- camps and offers bring both kinds of work
  select case when p ~* 'non.?clinical|groom|bath|salon|boarding|detangl|hygiene|\mspa\M' and p !~* 'consult' then 'nonclinical'
              when p ~* 'weekend camp|wednesday offer|happy hours|lab & gr camp|consultation & saloon' then 'camp' else 'clinical' end $$;

create or replace function paw.daily_refresh(p_from date default null) returns int
language plpgsql volatile security definer set search_path = paw, lab, calldesk, public as $$
declare t date := (now() at time zone 'Asia/Kolkata')::date; f date := coalesce(p_from, t - 45); n int;
begin
  drop table if exists _ds, _df, _dd;
  create temp table _ds on commit drop as
  select sale_date d, upper(trim(sales_unit)) unit, invoice_no, calldesk.norm_phone(client_phone) phone, amount
    from vetbuddy.sales where sale_date >= f and sale_date < t and nullif(trim(sales_unit), '') is not null and not paw.is_blr(billed_clinic);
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
        from calldesk.appointments where appt_date >= f and appt_date < t and nullif(trim(clinic), '') is not null and not paw.is_blr(clinic) group by 1, 2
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

-- times each client came, for the Lab Desk and the client page
create or replace function public.pd_visits(p_phones text[]) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public as $$
declare a lab.agents := lab.me(); us text[];
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  if cardinality(p_phones) > 5000 then raise exception 'too many numbers'; end if;
  us := paw.units_of(a);
  return coalesce((select jsonb_object_agg(v.phone, v.visits) from paw.visits v where v.phone = any (p_phones)
     and (us is null or exists (select 1 from paw.items i where i.phone = v.phone and i.unit = any (us)) or exists (select 1 from lab.board b where b.phone = v.phone and b.unit = any (us)))), '{}');
end $$;
revoke all on function public.pd_visits(text[]) from public;
grant execute on function public.pd_visits(text[]) to anon, authenticated;      -- checks the login itself

drop function if exists public.pd_list(text, text, text, text, text, text, int, int, text[]), public.pd_list(text, text, text, text, text, text, int, int, text[], text, date, date);
create or replace function public.pd_list(p_state text default 'live', p_type text default null, p_unit text default null, p_bucket text default null,
                                          p_show text default 'all', p_q text default null, p_offset int default 0, p_limit int default 200,
                                          p_called text[] default '{}', p_note text default null,
                                          p_note_from date default null, p_note_to date default null, p_kind text default null) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public set jit = off as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date; res jsonb;
        q text := nullif(lower(trim(coalesce(p_q, ''))), '');
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  if p_state not in ('live', 'dump') then raise exception 'unknown list'; end if;
  us := paw.units_of(a);
  with i as materialized (
    select id, phone collate "C" phone, type collate "C" "type", unit collate "C" unit, bucket, kind, due, score, calls_n > 0 or phone = any (p_called) called,
           q is null or lower(concat_ws(' ', client_name, pet_name, phone)) like '%' || q || '%' hit
      from paw.items where state = p_state and (us is null or unit = any (us))),
  s as materialized (select * from i where p_unit is null or unit = p_unit),
  g as materialized (                      -- one line per number
    select phone, bool_or(called) called, max(score) score, min(due) filter (where due >= t) next_due
      from s group by phone
    having bool_or(hit) and (p_type is null or bool_or(type = p_type and (p_bucket is null or bucket = p_bucket) and (p_kind is null or kind = p_kind)))),
  nt as materialized (                     -- the last note of each number
    select distinct on (phone) phone, outcome, callback_date cb, (created_at at time zone 'Asia/Kolkata')::date noted,
           jsonb_build_object('outcome', outcome, 'callback_date', callback_date, 'note', note, 'by', agent_name, 'at', created_at) note
      from paw.notes order by phone, created_at desc),
  n as materialized (
    select g.*, x.note, coalesce(x.cb <= t, false) cb_due from g left join nt x using (phone)
     where (p_note is null or case p_note when 'none' then x.outcome is null when 'any' then x.outcome is not null else x.outcome = p_note end)
       and (p_note_from is null or x.noted >= p_note_from) and (p_note_to is null or x.noted <= p_note_to)),
  f as materialized (select * from n where case p_show when 'red' then not called when 'green' then called when 'cb' then cb_due else true end),
  pg as materialized (
    select f.*, row_number() over (order by called, cb_due desc, next_due nulls last, score desc, phone) rn from f
     order by rn offset greatest(p_offset, 0) limit least(greatest(p_limit, 1), 500))
  select jsonb_build_object(
    'today', t, 'me', jsonb_build_object('name', a.name, 'role', a.role, 'units', a.units),
    'vetbuddy_to', (select result ->> 'vetbuddy_to' from paw.runs order by id desc limit 1),
    'refreshed_at', (select max(at) from paw.runs),
    'types', coalesce((select jsonb_object_agg(type, jsonb_build_object('n', c, 'called', k)) from (
                 select type, count(distinct phone) c, count(distinct phone) filter (where called) k from s group by type) z), '{}'),
    'buckets', coalesce((select jsonb_object_agg(bucket, c) from (select bucket, count(distinct phone) c from s where type = 'churned' group by bucket) z), '{}'),
    'kinds', coalesce((select jsonb_object_agg(type, x) from (select type, jsonb_object_agg(kind, c) x from (
                 select type, kind, count(distinct phone) c from s where kind is not null group by 1, 2) y group by type) z), '{}'),
    'units', coalesce((select jsonb_agg(jsonb_build_object('unit', unit, 'n', c, 'called', k) order by unit) from (
                 select unit, count(distinct phone) c, count(distinct phone) filter (where called) k from i where unit is not null group by unit) z), '[]'),
    'all', (select jsonb_build_object('n', count(distinct phone), 'called', count(distinct phone) filter (where called)) from s),
    'match', (select count(*) from n), 'match_called', (select count(*) from n where called), 'cb_due', (select count(*) from n where cb_due),
    'shown', (select count(*) from f),
    'rows', coalesce((select jsonb_agg(jsonb_build_object('phone', pg.phone, 'called', pg.called, 'note', pg.note, 'visits', (select v.visits from paw.visits v where v.phone = pg.phone collate "default")) || d.x || jsonb_build_object('next_appt',
                 (select to_char(min(ap.appt_date), 'YYYY-MM-DD') from calldesk.appointments ap where calldesk.norm_phone(ap.phone) = pg.phone collate "default"
                     and ap.appt_date between t and t + 30 and coalesce(ap.status, '') !~* 'cancel|no.?show')) order by pg.rn)
               from pg cross join lateral (
                 select jsonb_build_object('client_name', (array_agg(client_name order by id desc))[1], 'unit', (array_agg(unit order by id desc))[1], 'place', max(place), 'pets', string_agg(distinct pet_name, ', '),
                          'calls_n', max(calls_n), 'answered_n', max(answered_n), 'last_call_at', max(last_call_at), 'last_call_by', (array_agg(last_call_by order by last_call_at desc nulls last))[1],
                          'reasons', jsonb_agg(jsonb_build_object('type', type, 'pet', pet_name, 'reason', reason, 'due', due, 'bucket', bucket, 'kind', kind) order by due nulls last, id)) x
                   from paw.items where phone = pg.phone collate "default" and state = p_state and (us is null or unit = any (us)) and (p_unit is null or unit = p_unit)) d), '[]')) into res;
  return res;
end $$;

create or replace function paw.refresh(p_today date default null) returns jsonb
language plpgsql volatile security definer set search_path = paw, calldesk, public as $fn$
declare
  t   date := coalesce(p_today, (now() at time zone 'Asia/Kolkata')::date);
  mon date := date_trunc('week', t)::date;            -- this week's Monday
  m1  date := date_trunc('month', t)::date;
  m2  date := (date_trunc('month', t) + interval '1 month - 1 day')::date;
  vb  date;
  n_closed int; n_new int; n_dump int; n_back int; res jsonb;
begin
  perform pg_advisory_xact_lock(hashtext('paw.refresh'));
  select max(sale_date) into vb from vetbuddy.sales where sale_date < t;
  if vb is null then raise exception 'No VetBuddy bills found'; end if;

  drop table if exists _ps, _pp, _pc, _pi, _pn, _blk, _un, _lc, _vd, _vg, _lk, _ph;
  create temp table _ps on commit drop as
  select calldesk.norm_phone(client_phone) phone, paw.pet_no(client_id) pet_id, client_name, paw.pet_nm(patient_name) pet_name,
         nullif(patient_dob_text, '---') dob_text, sale_date, invoice_no, upper(trim(sales_unit)) unit, amount,
         case when item_name ~* '^Vaccination & Physical Examination' then item_name end item_name, nullif(trim(billed_clinic), '') clinic,
         not (plan_category ~* 'spa|saloon|groom|boarding|hygiene|food|toys|collar|other services|office' or item_name ~* '^(nail cutting|feather clipping)') clin,
         item_name ~* 'vaccin|nobivac|rabies|dhpp|tri ?cat|feligen|megava|lepto inj' and item_name !~* 'charges|post bite|advice|consultation –|cold chain' vac
    from vetbuddy.sales where client_id is not null and sale_date < t;
  delete from _ps where phone is null or phone !~ '^[6-9]\d{9}$' or pet_id is null;
  create index on _ps (phone, sale_date);
  create index on _ps (pet_id, sale_date);
  analyze _ps;

  insert into paw.visits as v (phone, visits, first_visit, last_visit)
  select phone, count(distinct sale_date), min(sale_date), max(sale_date) from _ps group by phone
  on conflict (phone) do update set visits = excluded.visits, first_visit = excluded.first_visit, last_visit = excluded.last_visit
   where (v.visits, v.first_visit, v.last_visit) is distinct from (excluded.visits, excluded.first_visit, excluded.last_visit);

  -- one row per pet (latest name, owner and unit; birth date as last typed)
  create temp table _pp on commit drop as
  select l.pet_id, l.phone, l.client_name, l.pet_name, l.unit, d.dob, g.first_visit, l.sale_date last_visit, g.spend
    from (select distinct on (pet_id) pet_id, phone, client_name, pet_name, unit, sale_date from _ps order by pet_id, sale_date desc) l
    join (select pet_id, min(sale_date) first_visit, coalesce(sum(amount), 0) spend from _ps group by pet_id) g using (pet_id)
    left join (select distinct on (pet_id) pet_id, paw.dob(dob_text) dob
                 from (select pet_id, dob_text, max(sale_date) d from _ps where dob_text is not null group by pet_id, dob_text) x
                order by pet_id, d desc) d using (pet_id);
  delete from _pp p where exists (select 1 from calldesk.deceased_pets d where d.pet_id = p.pet_id);
  create index on _pp (phone); create index on _pp (pet_id);
  analyze _pp;
  -- the clinic of the latest visit: the newest bill that names one, else the master files (bills before 20 Dec 2025)
  create temp table _lc on commit drop as
  select phone, clinic, case when unit ~ 'UNMAPPED' then paw.unit_of_clinic(clinic) else unit end from (select distinct on (phone) phone, clinic, unit from _ps where clinic is not null order by phone, sale_date desc) x
  union all
  select o.phone, o.clinic, paw.unit_of_clinic(o.clinic) from paw.old_unit o where not exists (select 1 from _ps s where s.phone = o.phone and s.clinic is not null)
  union all              -- until the master files are read: the Call Desk's copy (it knows no Palavakkam)
  select u.phone, upper(trim(u.last_unit)), paw.unit_of_clinic(u.last_unit) from calldesk.phone_unit u
   where not exists (select 1 from paw.old_unit) and nullif(trim(u.last_unit), '') is not null and not exists (select 1 from _ps s where s.phone = u.phone and s.clinic is not null);
  create temp table _un on commit drop as
  select distinct on (phone) phone, unit, case when clinic ~* 'palavakkam' then 'PALAVAKKAM' end place from _lc where not paw.is_blr(clinic) and unit !~ 'UNMAPPED' order by phone;
  create index on _un (phone); create index on _lc (phone);
  analyze _un; analyze _lc;
  alter table _pp add column place text;
  update _pp p set unit = coalesce((select u.unit from _un u where u.phone = p.phone), 'UNIT NOT KNOWN'), place = (select u.place from _un u where u.phone = p.phone)
   where p.unit is null or p.unit ~ 'UNMAPPED';

  -- numbers never to call
  create temp table _blk on commit drop as
  select phone from calldesk.exclusions x where phone is not null        -- the Bangalore block does not count for someone whose latest visit was elsewhere
     and not (coalesce(x.added_by, '') like 'Bangalore block%' and exists (select 1 from _un u where u.phone = x.phone))
  union select phone from calldesk.queue where outcome = 'dnd'
  union select phone from calldesk.deceased_map where all_dead
  union select phone from _lc where paw.is_blr(clinic);                  -- latest visit at Koramangala / Whitefield
  create index on _blk (phone);
  analyze _blk;

  -- one row per number
  create temp table _pc on commit drop as
  select phone, (array_agg(client_name order by last_visit desc))[1] client_name, (array_agg(unit order by last_visit desc))[1] unit,
         (array_agg(pet_name order by last_visit desc))[1] pet_name, (array_agg(pet_id order by last_visit desc))[1] pet_id,
         max(last_visit) last_visit, sum(coalesce(spend, 0)) spend, count(*) pets
    from _pp group by phone;
  -- the number's true last bill and its unit, also when that pet has died since
  update _pc c set last_visit = s.sale_date, unit = case when s.unit is null or s.unit ~ 'UNMAPPED' then c.unit else s.unit end
    from (select distinct on (phone) phone, sale_date, unit from _ps order by phone, sale_date desc) s
   where s.phone = c.phone and s.sale_date > c.last_visit;
  delete from _pc c where exists (select 1 from _blk b where b.phone = c.phone);
  alter table _pc add column place text;
  update _pc c set unit = u.unit, place = u.place from _un u where u.phone = c.phone and (c.unit is null or c.unit ~ 'UNMAPPED' or c.unit = 'UNIT NOT KNOWN' or u.place is not null);
  create index on _pc (phone);
  analyze _pc;
  -- people already on a list follow their latest visit too
  update paw.items i set unit = c.unit, place = c.place, pet_name = c.pet_name from _pc c
   where c.phone = i.phone and i.state <> 'closed' and i.type in ('churned', 'high') and (i.unit, i.place, i.pet_name) is distinct from (c.unit, c.place, c.pet_name);
  update paw.items i set unit = p.unit, place = p.place from _pp p
   where p.pet_id = i.pet_id and p.phone = i.phone and i.state <> 'closed' and i.type in ('birthday', 'vaccine') and (i.unit, i.place) is distinct from (p.unit, p.place);

  -- ---- 1. who leaves
  update paw.items i set state = 'closed', closed_on = t, closed_why = 'came', visit_date = v.sale_date, visit_unit = v.unit
    from paw.items i2
    join lateral (select s.sale_date, s.unit from _ps s where s.phone = i2.phone and s.sale_date > i2.bills_to
                     and (i2.type <> 'otherpet' or s.pet_id = i2.pet_id) order by s.sale_date limit 1) v on true
   where i.id = i2.id and i2.state <> 'closed';
  get diagnostics n_closed = row_count;
  update paw.items i set state = 'closed', closed_on = t, closed_why = 'rescheduled'
   where i.state <> 'closed' and i.type = 'noshow'
     and exists (select 1 from calldesk.appointments b where calldesk.norm_phone(b.phone) = i.phone and b.appt_id <> i.cycle
                    and b.appt_date >= i.due and coalesce(b.status, '') !~* 'cancel|no.?show');
  update paw.items i set state = 'closed', closed_on = t, closed_why = 'blocked'
   where i.state <> 'closed' and exists (select 1 from _blk b where b.phone = i.phone);
  update paw.items i set state = 'closed', closed_on = t, closed_why = 'deceased'
   where i.state <> 'closed' and i.pet_id <> '' and i.type <> 'churned' and exists (select 1 from calldesk.deceased_pets d where d.pet_id = i.pet_id);

  -- ---- 2. who qualifies today
  create temp table _pn (phone text, type text, pet_id text, cycle text, bucket text, client_name text, pet_name text, unit text,
                         reason text, due date, score numeric) on commit drop;

  insert into _pn
  select p.phone, 'birthday', p.pet_id, to_char(t, 'YYYY-MM'), null, p.client_name, p.pet_name, p.unit,
         'Birthday on ' || to_char(x.bday, 'DD Mon') || ' - turns ' || (extract(year from t) - extract(year from p.dob))::int, x.bday, p.spend
    from _pp p cross join lateral (select m1 + least(extract(day from p.dob)::int, extract(day from m2)::int) - 1 bday) x
   where extract(month from p.dob) = extract(month from t) and extract(year from p.dob) < extract(year from t)
     and p.last_visit >= t - 365;

  create temp table _pi on commit drop as
  select phone, unit, invoice_no, max(sale_date) d, sum(amount) amt from _ps where invoice_no is not null
   group by phone, unit, invoice_no having sum(amount) > 0;
  create temp table _ph on commit drop as
  select phone, avg(amt) abv, count(*) n, max(amt) top, (array_agg(d order by amt desc, d desc))[1] top_d from _pi group by phone;
  create index on _ph (phone);
  analyze _ph;
  insert into _pn
  select c.phone, 'high', '', to_char(c.last_visit, 'YYYY-MM-DD'), null, c.client_name, c.pet_name, c.unit,
         concat_ws(' and ', case when h.top > 15000 then 'Biggest bill Rs ' || to_char(round(h.top), 'FM99,99,99,999') || ' on ' || to_char(h.top_d, 'DD Mon YYYY') end,
                            case when h.abv > 10000 then 'average bill Rs ' || to_char(round(h.abv), 'FM99,99,99,999') || ' (' || h.n || case when h.n = 1 then ' bill)' else ' bills)' end end),
         null, h.top
    from _pc c join _ph h on h.phone = c.phone
   where (h.abv > 10000 or h.top > 15000) and c.last_visit between t - 59 and t - 7
     and not exists (select 1 from paw.items i where i.phone = c.phone and i.type = 'high' and (i.state <> 'closed' or i.closed_on > t - 30));

  -- vaccine chart: the same rules as the Call Desk (calldesk.build_list, "vaccine_course")
  -- every pet's next vaccines, whenever they are due
  create temp table _vd on commit drop as
  select p.phone, p.pet_id, v.due, v.nxt, v.last_item, v.last_date
    from _pp p
    join (select pet_id,
                 (array_agg(item_name order by sale_date desc) filter (where item_name ~* 'DHPP|TRI ?Cat'))[1] core_item,
                 max(sale_date) filter (where item_name ~* 'DHPP|TRI ?Cat') core_date,
                 (array_agg(item_name order by sale_date desc) filter (where item_name ~* '^Vaccination & Physical Examination - Anti Rabies' and item_name !~* 'post bite'))[1] rab_item,
                 max(sale_date) filter (where item_name ~* '^Vaccination & Physical Examination - Anti Rabies' and item_name !~* 'post bite') rab_date,
                 (array_agg(item_name order by sale_date desc) filter (where item_name ~ '\mKC\M'))[1] kc_item,
                 max(sale_date) filter (where item_name ~ '\mKC\M') kc_date
            from _ps where item_name ~* '^Vaccination & Physical Examination' group by pet_id) e on e.pet_id = p.pet_id
    cross join lateral (
      select regexp_replace(x.last_item, '^Vaccination & Physical Examination\s*-\s*', '') last_item, x.last_date, x.nxt,
             greatest(coalesce(case when p.dob < x.last_date then p.dob + x.age end, x.last_date + x.gap), x.last_date + x.min_gap) due
        from (select e.core_item last_item, e.core_date last_date,
                     case when e.core_item ~* 'DHPP' then 'DHPPIL' else 'TRI Cat' end ||
                     case when e.core_item ~* 'uv\s*-\s*booster' then ' + ARV (Annual)' when e.core_item ~* '\(\s*uv\s*\)' then ' + ARV (UV - Booster)'
                          when e.core_item ~* 'primary' then ' (1st booster)' when e.core_item ~* '1st booster' then ' + ARV (2nd booster)'
                          when e.core_item ~* '2nd booster' then ' + ARV (3rd booster)' else ' + ARV (Annual)' end nxt,
                     case when e.core_item ~* 'uv' then null when e.core_item ~* 'primary' then 66 when e.core_item ~* '1st booster' then 90
                          when e.core_item ~* '2nd booster' then 111 when e.core_item ~* '3rd booster' then 365 end age,
                     case when e.core_item ~* 'uv\s*-\s*booster' then 344 when e.core_item ~* '\(\s*uv\s*\)' then 21 when e.core_item ~* 'primary' then 21
                          when e.core_item ~* '1st booster' then 24 when e.core_item ~* '2nd booster' then 21 when e.core_item ~* '3rd booster' then 254 else 365 end gap,
                     case when e.core_item ~* 'annual' then 300 when e.core_item ~* '3rd booster|uv\s*-\s*booster' then 120 else 14 end min_gap
               where e.core_item is not null
              union all
              select e.rab_item, e.rab_date, 'Anti Rabies (' || case when e.rab_item ~* 'primary' then 'Booster' else 'Annual' end || ')',
                     case when e.rab_item ~* 'primary' then 111 when e.rab_item ~* 'booster' then 365 end,
                     case when e.rab_item ~* 'primary' then 21 when e.rab_item ~* 'booster' then 254 else 365 end,
                     case when e.rab_item ~* 'annual' then 300 when e.rab_item ~* 'booster' then 120 else 14 end
               where e.rab_item is not null and not (coalesce(e.core_item, '') ~* 'ARV' and e.core_date >= e.rab_date)
              union all
              select e.kc_item, e.kc_date, case when e.kc_item ~* 'primary' then 'Kennel cough (Booster)' else 'Kennel cough (Annual)' end, null,
                     case when e.kc_item ~* 'primary' then 21 else 365 end, 14
               where e.kc_item is not null and e.kc_item !~* 'DHPP|TRI ?Cat') x) v;
  -- given since under another name (Nobivac ..., INJ Rabies ...): any vaccine bill well after the last one on the chart
  create temp table _vg on commit drop as select pet_id, max(sale_date) given from _ps where vac group by pet_id;
  create index on _vg (pet_id); create index on _vd (pet_id);
  analyze _vg; analyze _vd;
  delete from _vd v using _vg g where g.pet_id = v.pet_id and g.given >= v.due - 30 and g.given > v.last_date + 7;
  insert into _pn
  select p.phone, 'vaccine', p.pet_id, 'due ' || to_char(min(v.due), 'YYYY-MM-DD'), null, p.client_name, p.pet_name, p.unit,
         string_agg('Vaccine due ' || to_char(v.due, 'DD Mon') || ': ' || v.nxt || ' (last ' || v.last_item || ' on ' || to_char(v.last_date, 'DD Mon YYYY') || ')', '; ' order by v.due),
         min(v.due), p.spend
    from _vd v join _pp p on p.pet_id = v.pet_id where v.due between m1 and m2
   group by p.phone, p.pet_id, p.client_name, p.pet_name, p.unit, p.spend;
  -- the yearly date of the last vaccine falls in this month: given in Dec 2022 and never since = due in Dec 2026
  insert into _pn
  select p.phone, 'vaccine', p.pet_id, 'due ' || to_char(x.due, 'YYYY-MM-DD'), null, p.client_name, p.pet_name, p.unit,
         'Yearly vaccine due ' || to_char(x.due, 'DD Mon') || ' (last vaccine ' || to_char(g.given, 'DD Mon YYYY') || ')', x.due, p.spend
    from _vg g join _pp p on p.pet_id = g.pet_id
    cross join lateral (select m1 + least(extract(day from g.given)::int, extract(day from m2)::int) - 1 due) x
   where extract(month from g.given) = extract(month from t) and g.given < m1 - 300
     and not exists (select 1 from _pn n where n.type = 'vaccine' and n.pet_id = p.pet_id);
  -- reminders the clinic set in VetBuddy
  insert into _pn
  select distinct on (p.pet_id) p.phone, 'vaccine', p.pet_id, 'due ' || to_char(r.due, 'YYYY-MM-DD'), null, p.client_name, p.pet_name, p.unit,
         'Vaccine due ' || to_char(r.due, 'DD Mon') || ' (' || r.purpose || ') - reminder set in VetBuddy', r.due, p.spend
    from calldesk.reminders r join _pp p on p.pet_id = r.patient_id
   where r.due between m1 and m2 and r.purpose ~* 'vaccin|booster|rabies|dhpp|tri ?cat|arv|lepto|kennel|corona'
     and not exists (select 1 from _ps s where s.pet_id = p.pet_id and s.sale_date >= r.due - 14 and s.vac)
     and not exists (select 1 from _pn n where n.type = 'vaccine' and n.pet_id = p.pet_id)
   order by p.pet_id, r.due;

  insert into _pn
  select distinct on (x.phone) x.phone, 'noshow', coalesce(paw.pet_no(x.pet), ''), x.appt_id, null, coalesce(nullif(x.client, ''), c.client_name),
         coalesce(paw.pet_nm(x.pet), c.pet_name), coalesce(upper(trim(x.clinic)), c.unit),
         'Did not come for the appointment on ' || to_char(x.appt_date, 'DD Mon') ||
         coalesce(', ' || substring(x.appt_time from '(?i)\d{1,2}:\d{2}\s*[ap]m'), '') || coalesce(' (' || nullif(x.appt_type, '') || ')', '') || ' - not rescheduled',
         x.appt_date, coalesce(c.spend, 0)
    from (select ap.*, calldesk.norm_phone(ap.phone) p10 from calldesk.appointments ap
           where ap.appt_date >= least(m1, t - 1) and ap.appt_date < t and ap.status ~* 'no.?show' and not paw.is_blr(ap.clinic)) y
    cross join lateral (select y.p10 phone, y.appt_id, y.appt_date, y.appt_time, y.appt_type, y.client, y.pet, y.clinic) x
    left join _pc c on c.phone = x.phone
   where x.phone ~ '^[6-9]\d{9}$'
     and not exists (select 1 from calldesk.deceased_pets d where d.pet_id = paw.pet_no(x.pet))
     and not exists (select 1 from _blk b where b.phone = x.phone)
     and not exists (select 1 from _ps s where s.phone = x.phone and s.sale_date >= x.appt_date)
     and not exists (select 1 from calldesk.appointments b where calldesk.norm_phone(b.phone) = x.phone and b.appt_id <> x.appt_id
                        and b.appt_date >= x.appt_date and coalesce(b.status, '') !~* 'cancel|no.?show')
   order by x.phone, x.appt_date desc, x.appt_id;

  insert into _pn
  select p.phone, 'otherpet', p.pet_id, to_char(t, 'YYYY-MM'), null, p.client_name, p.pet_name, coalesce(b.unit, p.unit),
         b.pet_name || ' was billed on ' || to_char(b.sale_date, 'DD Mon') || ', but ' || coalesce(p.pet_name, 'this pet') || ' has not come this month (last visit ' || to_char(p.last_visit, 'DD Mon YYYY') || ')',
         null, p.spend
    from _pc c join _pp p on p.phone = c.phone
    join lateral (select coalesce(s.pet_name, 'Another pet') pet_name, s.sale_date, s.unit from _ps s
                   where s.phone = c.phone and s.pet_id <> p.pet_id and s.sale_date >= m1 and exists (select 1 from _pp z where z.pet_id = s.pet_id) order by s.sale_date desc limit 1) b on true
   where c.pets between 2 and 9 and p.last_visit < m1 and p.last_visit >= t - 365;

  create index on _pn (phone);
  analyze _pn;
  -- churned numbers: which part they belong to (the first that fits) and what to tell the caller
  create temp table _lk on commit drop as
  select c.phone, case when h.top > 15000 or h.abv > 10000 then 'high' when o.since is not null then 'vaccine' when c.pets > 1 then 'multi'
                       when not coalesce(e.ever, false) then 'groomonly' when e.last_clin then 'clinical' else 'nonclinical' end kind,
         case when t - c.last_visit > 365 then '365+' when t - c.last_visit > 180 then '180-365' when t - c.last_visit > 90 then '90-180' else '60-90' end bucket,
         concat_ws(', ', 'Last visit ' || to_char(c.last_visit, 'DD Mon YYYY') || case when e.last_clin then ' (clinical)' else ' (non-clinical)' end,
                   case when h.top > 15000 then 'biggest bill Rs ' || to_char(round(h.top), 'FM99,99,99,999') end,
                   case when o.since is not null then 'vaccine overdue since ' || to_char(o.since, 'Mon YYYY') end,
                   case when c.pets > 1 then c.pets || ' pets' end,
                   case when not coalesce(e.ever, false) then 'never came for clinical or vaccine' end,
                   case when c.spend > 0 then 'spent Rs ' || to_char(round(c.spend), 'FM99,99,99,999') || ' so far' end) reason
    from _pc c
    left join _ph h on h.phone = c.phone
    left join (select phone, min(d) since from (
                 select phone, pet_id, min(due) d from _vd group by phone, pet_id
                 union all select p.phone, p.pet_id, g.given + 365 from _pp p join _vg g on g.pet_id = p.pet_id where not exists (select 1 from _vd v where v.pet_id = p.pet_id)) z
                where d < m1 group by phone) o on o.phone = c.phone
    left join (select s.phone, bool_or(s.clin or s.vac) ever, coalesce(bool_or(s.clin or s.vac) filter (where s.sale_date = k.last_visit), false) last_clin
                 from _ps s join _pc k on k.phone = s.phone where k.last_visit <= t - 60 group by s.phone) e on e.phone = c.phone
   where c.last_visit <= t - 60;
  create index on _lk (phone);
  analyze _lk;
  -- churned: last visit 60 days ago or more, back to 2019, and NO other reason to call
  delete from paw.items i using _pc c where c.phone = i.phone and i.type = 'high' and i.state = 'live' and i.calls_n = 0 and c.last_visit <= t - 60;   -- now in Churned
  delete from paw.items i where i.type = 'churned' and i.state = 'live'
     and (exists (select 1 from _pn n where n.phone = i.phone) or exists (select 1 from paw.items x where x.phone = i.phone and x.type <> 'churned' and x.state <> 'closed'));
  insert into _pn
  select c.phone, 'churned', '', to_char(c.last_visit, 'YYYY-MM-DD') || '/' || to_char(mon, 'YYYY-MM-DD'),
         k.bucket, c.client_name, c.pet_name, c.unit, k.reason, null, c.spend
    from _pc c join _lk k on k.phone = c.phone
   where c.last_visit <= t - 60
     and not exists (select 1 from _pn n where n.phone = c.phone)
     and not exists (select 1 from paw.items i where i.phone = c.phone and (i.state <> 'closed' or (i.type = 'churned' and i.added_on > t - 90)));
  drop table if exists _op;
  create temp table _op on commit drop as select phone, type, pet_id from paw.items where state <> 'closed';
  create index on _op (phone);
  analyze _op;
  -- ---- 3. add the new ones (the same reason is never open twice, and never twice in one cycle)
  insert into paw.items (phone, type, pet_id, cycle, bucket, client_name, pet_name, unit, reason, due, score, added_on, bills_to, week_start)
  select n.phone, n.type, n.pet_id, n.cycle, n.bucket, n.client_name, n.pet_name, n.unit, n.reason, n.due, coalesce(n.score, 0), t, vb, mon
    from _pn n
   where not exists (select 1 from _blk b where b.phone = n.phone)
     and not exists (select 1 from _op i where i.phone = n.phone and i.type = n.type and i.pet_id = n.pet_id)
  on conflict (phone, type, pet_id, cycle) do nothing;
  get diagnostics n_new = row_count;
  update paw.items i set kind = k.kind, bucket = k.bucket, reason = k.reason from _lk k
   where k.phone = i.phone and i.type = 'churned' and i.state <> 'closed' and (i.kind, i.bucket, i.reason) is distinct from (k.kind, k.bucket, k.reason);
  update paw.items i set kind = paw.appt_kind(a.appt_type), reason = regexp_replace(i.reason, ' - not rescheduled$', ', not rescheduled')
    from calldesk.appointments a where a.appt_id = i.cycle and i.type = 'noshow' and i.state <> 'closed' and i.kind is null;
  update paw.items i set place = u.place from _un u where u.phone = i.phone and i.added_on = t and i.state = 'live' and u.place is not null and i.place is null and i.unit = u.unit;

  -- ---- 4. Runo calls since the number came on the list / into the Dump
  update paw.items i set calls_n = k.n, answered_n = k.ans, last_call_at = k.last_at, last_call_by = k.last_by
    from paw.items i2
    cross join lateral (select count(*)::int n, (count(*) filter (where c.answered))::int ans, max(c.call_at) last_at,
                               (array_agg(replace(coalesce(c.line, c.agent), 'Sanchu ', '') order by c.call_at desc))[1] last_by
                          from calldesk.calls c where c.phone = i2.phone and c.source = 'Runo' and c.direction = 'out'
                           and c.call_at >= coalesce(i2.dumped_on, i2.added_on) and c.call_at < t) k
   where i.id = i2.id and i2.state <> 'closed' and (i2.calls_n, i2.last_call_at) is distinct from (k.n, k.last_at);

  -- ---- 5. Monday: numbers called last week go to the Dump. Not called yet = they stay; the month's lists end with the month.
  --      A birthday or vaccine still ahead stays until its date.
  --      A new reason brings a number back.
  drop table if exists _st;
  create temp table _st on commit drop as select distinct phone from paw.items where state = 'live'
                  and (added_on >= mon or last_call_at >= mon                                            -- new or called this week
                       or (type in ('birthday', 'vaccine') and due >= t)
                       or (calls_n = 0 and (type in ('churned', 'high') or added_on >= m1 or due >= m1)));
  create index on _st (phone);
  analyze _st;
  update paw.items i set state = 'dump', dumped_on = t, calls_n = 0, answered_n = 0, last_call_at = null, last_call_by = null
   where i.state = 'live' and not exists (select 1 from _st s where s.phone = i.phone);
  get diagnostics n_dump = row_count;
  update paw.items i set state = 'live', dumped_on = null, week_start = mon
   where i.state = 'dump' and exists (select 1 from _st s where s.phone = i.phone);
  get diagnostics n_back = row_count;

  res := jsonb_build_object('today', t, 'vetbuddy_to', vb, 'left', n_closed, 'added', n_new, 'to_dump', n_dump, 'back_from_dump', n_back,
           'live', (select jsonb_object_agg(type, n) from (select type, count(*) n from paw.items where state = 'live' group by 1) x),
           'dump', (select count(*) from paw.items where state = 'dump'));
  insert into paw.runs (result) values (res);
  return res;
end $fn$;

revoke all on function public.pd_overview(date, date), public.pd_list(text, text, text, text, text, text, int, int, text[], text, date, date, text) from public;
grant execute on function public.pd_overview(date, date), public.pd_list(text, text, text, text, text, text, int, int, text[], text, date, date, text) to anon, authenticated;   -- each one checks the login itself

delete from paw.daily where unit ~ 'UNMAPPED' or paw.is_blr(unit);
select paw.daily_refresh('2024-01-01');
-- a deceased pet never gets on the Lab Desk (lab.refresh rebuilds the board every morning and did not check)
create or replace function lab.skip_deceased() returns trigger language plpgsql security definer set search_path = lab, public as $$
begin
  if exists (select 1 from calldesk.deceased_pets d where d.pet_id = new.pet_id::text) then return null; end if;
  return new;
end $$;
revoke all on function lab.skip_deceased() from public, anon, authenticated;
drop trigger if exists board_skip_deceased on lab.board;
create trigger board_skip_deceased before insert on lab.board for each row execute function lab.skip_deceased();
delete from lab.board b using calldesk.deceased_pets d where d.pet_id = b.pet_id::text;

-- "Other pets" rows are written again, so none of them names a deceased pet
delete from paw.items where type = 'otherpet' and state = 'live' and calls_n = 0;
-- refill the lists
select paw.refresh() as result;
revoke all on function paw.is_blr(text), paw.unit_of_clinic(text), paw.appt_kind(text) from public, anon, authenticated;
grant execute on function paw.is_blr(text), paw.unit_of_clinic(text), paw.appt_kind(text) to vb_loader;
commit;
notify pgrst, 'reload schema';

-- how many clients are on each list now
select coalesce(type, 'ALL CLIENTS') as list, coalesce(kind, case when type is null then '' else 'total' end) as split, count(distinct phone) as clients
  from paw.items where state = 'live' group by grouping sets ((), (type), (type, kind)) having not (grouping(kind) = 0 and max(kind) is null) order by type nulls first, clients desc;
