-- =====================================================================
-- 72  PawDesk: Home, Sanchu Connect and Dump (21 Dec 2026)
--
--   PawDesk = the old Lab Desk site (same logins, lab.agents) with new tabs. This file adds what they read.
--   paw.items     one row per number + list + pet: who to call and why. Filled by paw.refresh() every morning,
--                 right after lab.refresh() (lab_tracker_load.py), so after each VetBuddy export.
--   paw.notes     what the caller wrote about a number.
--
--   Lists (type)
--     birthday    pet's birthday is this month, pet seen in the last year
--     high        average bill above Rs 10,000, or last bill above Rs 15,000, or both (bills since 20 Dec 2025);
--                 last visit 7 days to a year ago; after a new bill not again for 30 days
--     vaccine     next vaccine falls due this month and is not given yet (Call Desk's vaccine chart + VetBuddy reminders)
--     noshow      appointment marked No Show yesterday (or the day before), no other appointment since, no bill since.
--                 Leaves the list as soon as a new appointment is seen.
--     churned     last visit 60-90 / 90-180 / 180-365 / 365+ days ago; 100 a week per unit, highest spend first
--                 (25 from each group, a short group is filled from the others)
--     otherpet    2 to 9 pets on the number, one billed this month, this pet has not come this month (seen in the last year)
--   Never listed: deceased pets, DND / wrong / all-deceased numbers.
--   A number leaves on the first bill after it was added (otherpet: a bill for that pet).
--   Every Monday last week's numbers go to the Dump. Birthdays and vaccines still ahead stay until their date has passed.
--   A number is never in both: a new reason brings it back from the Dump.
--   Called (green) = a Runo outgoing call since it was added (in the Dump: since it was moved there).
--
--   Nothing existing is changed. Run in pgAdmin on the Supabase database (F5). Safe to run again. Undo: sql/72_undo.sql
-- =====================================================================
begin;
set local statement_timeout = '15min';

create schema if not exists paw;
revoke all on schema paw from public, anon, authenticated;

create table if not exists paw.items (
  id           bigserial primary key,
  phone        text not null,
  type         text not null check (type in ('birthday', 'high', 'vaccine', 'noshow', 'churned', 'otherpet')),
  pet_id       text not null default '',
  cycle        text not null,            -- the same reason is added once per cycle (month, due date, appointment ...)
  bucket       text,                     -- churned: 60-90 | 90-180 | 180-365 | 365+
  client_name  text,
  pet_name     text,
  unit         text,
  reason       text not null,
  due          date,
  score        numeric not null default 0,
  added_on     date not null,
  bills_to     date not null,            -- VetBuddy data went up to this day when it was added; a later bill closes it
  week_start   date not null,
  state        text not null default 'live' check (state in ('live', 'dump', 'closed')),
  dumped_on    date,
  closed_on    date,
  closed_why   text,                     -- came | rescheduled | blocked | deceased
  visit_date   date,
  visit_unit   text,
  calls_n      int not null default 0,   -- Runo outgoing since added / moved to the Dump, up to the last call load
  answered_n   int not null default 0,
  last_call_at timestamp,
  last_call_by text,
  unique (phone, type, pet_id, cycle)
);
create index if not exists items_open on paw.items (state, unit) where state <> 'closed';
create index if not exists items_phone on paw.items (phone);
create index if not exists items_closed on paw.items (visit_date) where state = 'closed';

create table if not exists paw.notes (
  id            bigserial primary key,
  phone         text not null,
  unit          text,
  outcome       text not null,
  callback_date date,
  note          text,
  agent_id      int references lab.agents (id),
  agent_name    text,
  created_at    timestamptz not null default now()
);
create index if not exists paw_notes_phone on paw.notes (phone, created_at desc);

create table if not exists paw.runs (id serial primary key, at timestamptz not null default now(), result jsonb);
revoke all on all tables in schema paw from public, anon, authenticated;

create or replace function paw.pet_no(p text) returns text language sql immutable as $$
  select nullif(trim(substring(p from '\(([^)]*)\)')), '') $$;
create or replace function paw.pet_nm(p text) returns text language sql immutable as $$
  select nullif(trim(regexp_replace(regexp_replace(coalesce(p, ''), '&nbsp;?', '', 'gi'), '\s*\(\d+\).*$', '')), '') $$;
create or replace function paw.dob(p text) returns date language plpgsql immutable as $$
begin
  if p ~ '^[A-Z][a-z]{2}, \d{2} \d{4}$' then return to_date(p, 'Mon, DD YYYY'); end if;
  return null;
exception when others then return null;      -- an impossible date in VetBuddy
end $$;

-- ------------------------------------------------------------------ morning refresh
create or replace function paw.refresh(p_today date default null) returns jsonb
language plpgsql volatile security definer set search_path = paw, calldesk, public as $fn$
declare
  t   date := coalesce(p_today, (now() at time zone 'Asia/Kolkata')::date);
  mon date := date_trunc('week', t)::date;            -- this week's Monday
  m1  date := date_trunc('month', t)::date;
  m2  date := (date_trunc('month', t) + interval '1 month - 1 day')::date;
  vb  date;
  per_unit constant int := 100;                       -- churned numbers per unit per week
  n_closed int; n_new int; n_dump int; n_back int; res jsonb;
begin
  perform pg_advisory_xact_lock(hashtext('paw.refresh'));
  select max(sale_date) into vb from vetbuddy.sales where sale_date < t;
  if vb is null then raise exception 'No VetBuddy bills found'; end if;

  drop table if exists _ps, _pp, _pc, _pi, _pn, _blk;
  create temp table _ps on commit drop as
  select calldesk.norm_phone(client_phone) phone, paw.pet_no(client_id) pet_id, client_name, paw.pet_nm(patient_name) pet_name,
         patient_dob_text dob_text, sale_date, invoice_no, upper(trim(sales_unit)) unit, amount, item_name, plan_category
    from vetbuddy.sales where client_id is not null and sale_date < t;
  delete from _ps where phone is null or phone !~ '^[6-9]\d{9}$' or pet_id is null;
  create index on _ps (phone, sale_date);
  create index on _ps (pet_id, sale_date);
  analyze _ps;

  -- one row per pet: bills since 20 Dec 2025 + the compact older history
  create temp table _pp on commit drop as
  select distinct on (pet_id) pet_id, phone, client_name, pet_name, unit, dob, first_visit, last_visit, spend
    from (select pet_id, phone, client_name, pet_name, unit,
                 max(paw.dob(dob_text)) over w dob, min(sale_date) over w first_visit, sale_date last_visit, sum(amount) over w spend, 0 src
            from _ps window w as (partition by pet_id)
          union all
          select coalesce(paw.pet_no(client_id), pet_key), phone, client_name, paw.pet_nm(pet_name), upper(trim(unit)), paw.dob(dob_text),
                 first_visit, last_visit, spend, 1
            from vetbuddy.sales_old_pets where phone ~ '^[6-9]\d{9}$') x
   order by pet_id, src, last_visit desc;
  update _pp p set dob = coalesce(p.dob, paw.dob(o.dob_text)), first_visit = least(p.first_visit, o.first_visit), spend = coalesce(p.spend, 0) + coalesce(o.spend, 0)
    from vetbuddy.sales_old_pets o
   where coalesce(paw.pet_no(o.client_id), o.pet_key) = p.pet_id and p.last_visit > o.last_visit;
  delete from _pp p where exists (select 1 from calldesk.deceased_pets d where d.pet_id = p.pet_id);
  create index on _pp (phone); create index on _pp (pet_id);
  analyze _pp;

  -- numbers never to call
  create temp table _blk on commit drop as
  select phone from calldesk.exclusions where phone is not null
  union select phone from calldesk.queue where outcome = 'dnd'
  union select phone from calldesk.deceased_map where all_dead;
  create index on _blk (phone);
  analyze _blk;

  -- one row per number
  create temp table _pc on commit drop as
  select phone, (array_agg(client_name order by last_visit desc))[1] client_name, (array_agg(unit order by last_visit desc))[1] unit,
         (array_agg(pet_name order by last_visit desc))[1] pet_name, (array_agg(pet_id order by last_visit desc))[1] pet_id,
         max(last_visit) last_visit, sum(coalesce(spend, 0)) spend, count(*) pets
    from _pp group by phone;
  -- the number's true last bill and its unit, also when that pet has died since
  update _pc c set last_visit = s.sale_date, unit = coalesce(s.unit, c.unit)
    from (select distinct on (phone) phone, sale_date, unit from _ps order by phone, sale_date desc) s
   where s.phone = c.phone and s.sale_date > c.last_visit;
  delete from _pc c where exists (select 1 from _blk b where b.phone = c.phone);
  create index on _pc (phone);
  analyze _pc;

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
  insert into _pn
  select c.phone, 'high', '', to_char(c.last_visit, 'YYYY-MM-DD'), null, c.client_name, c.pet_name, c.unit,
         concat_ws(' and ', case when h.abv > 10000 then 'average bill Rs ' || to_char(round(h.abv), 'FM99,99,99,999') || ' (' || h.n || case when h.n = 1 then ' bill)' else ' bills)' end end,
                            case when h.last_amt > 15000 then 'last bill Rs ' || to_char(round(h.last_amt), 'FM99,99,99,999') || ' on ' || to_char(h.last_d, 'DD Mon') end),
         null, greatest(h.abv, h.last_amt)
    from _pc c join (select phone, avg(amt) abv, count(*) n, (array_agg(amt order by d desc, amt desc))[1] last_amt, max(d) last_d
                       from _pi group by phone) h on h.phone = c.phone
   where (h.abv > 10000 or h.last_amt > 15000) and c.last_visit between t - 365 and t - 7
     and not exists (select 1 from paw.items i where i.phone = c.phone and i.type = 'high' and (i.state <> 'closed' or i.closed_on > t - 30));

  -- vaccine chart: the same rules as the Call Desk (calldesk.build_list, "vaccine_course")
  insert into _pn
  select p.phone, 'vaccine', p.pet_id, 'due ' || to_char(min(v.due), 'YYYY-MM-DD'), null, p.client_name, p.pet_name, p.unit,
         string_agg('Vaccine due ' || to_char(v.due, 'DD Mon') || ': ' || v.nxt || ' (last ' || v.last_item || ' on ' || to_char(v.last_date, 'DD Mon YYYY') || ')', '; ' order by v.due),
         min(v.due), p.spend
    from _pp p
    join (select pet_id,
                 (array_agg(item_name order by sale_date desc) filter (where item_name ~* 'DHPP|TRI ?Cat'))[1] core_item,
                 max(sale_date) filter (where item_name ~* 'DHPP|TRI ?Cat') core_date,
                 (array_agg(item_name order by sale_date desc) filter (where item_name ~* '^Vaccination & Physical Examination - Anti Rabies' and item_name !~* 'post bite'))[1] rab_item,
                 max(sale_date) filter (where item_name ~* '^Vaccination & Physical Examination - Anti Rabies' and item_name !~* 'post bite') rab_date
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
               where e.rab_item is not null and not (coalesce(e.core_item, '') ~* 'ARV' and e.core_date >= e.rab_date)) x) v
   where v.due between m1 and m2
   group by p.phone, p.pet_id, p.client_name, p.pet_name, p.unit, p.spend;
  -- last vaccine before 20 Dec 2025 (compact history): the annual falls due a year later
  insert into _pn
  select p.phone, 'vaccine', p.pet_id, 'due ' || to_char(o.last_vaccination + 365, 'YYYY-MM-DD'), null, p.client_name, p.pet_name, p.unit,
         'Annual vaccine due ' || to_char(o.last_vaccination + 365, 'DD Mon') || ' (last vaccine ' || to_char(o.last_vaccination, 'DD Mon YYYY') || ')',
         o.last_vaccination + 365, p.spend
    from _pp p join vetbuddy.sales_old_pets o on coalesce(paw.pet_no(o.client_id), o.pet_key) = p.pet_id
   where o.last_vaccination + 365 between m1 and m2
     and not exists (select 1 from _ps s where s.pet_id = p.pet_id and s.item_name ~* '^Vaccination & Physical Examination')
     and not exists (select 1 from _pn n where n.type = 'vaccine' and n.pet_id = p.pet_id);
  -- reminders the clinic set in VetBuddy
  insert into _pn
  select distinct on (p.pet_id) p.phone, 'vaccine', p.pet_id, 'due ' || to_char(r.due, 'YYYY-MM-DD'), null, p.client_name, p.pet_name, p.unit,
         'Vaccine due ' || to_char(r.due, 'DD Mon') || ' (' || r.purpose || ') - reminder set in VetBuddy', r.due, p.spend
    from calldesk.reminders r join _pp p on p.pet_id = r.patient_id
   where r.due between m1 and m2 and r.purpose ~* 'vaccin|booster|rabies|dhpp|tri ?cat|arv|lepto|kennel|corona'
     and not exists (select 1 from _ps s where s.pet_id = p.pet_id and s.sale_date >= r.due - 14 and s.item_name ~* '^Vaccination & Physical Examination')
     and not exists (select 1 from _pn n where n.type = 'vaccine' and n.pet_id = p.pet_id)
   order by p.pet_id, r.due;

  insert into _pn
  select distinct on (x.phone) x.phone, 'noshow', coalesce(paw.pet_no(x.pet), ''), x.appt_id, null, coalesce(nullif(x.client, ''), c.client_name),
         coalesce(paw.pet_nm(x.pet), c.pet_name), coalesce(upper(trim(x.clinic)), c.unit),
         'Did not come for the appointment on ' || to_char(x.appt_date, 'DD Mon') ||
         coalesce(', ' || substring(x.appt_time from '(?i)\d{1,2}:\d{2}\s*[ap]m'), '') || coalesce(' (' || nullif(x.appt_type, '') || ')', '') || ' - not rescheduled',
         x.appt_date, coalesce(c.spend, 0)
    from (select ap.*, calldesk.norm_phone(ap.phone) p10 from calldesk.appointments ap
           where ap.appt_date between t - 2 and t - 1 and ap.status ~* 'no.?show') y
    cross join lateral (select y.p10 phone, y.appt_id, y.appt_date, y.appt_time, y.appt_type, y.client, y.pet, y.clinic) x
    left join _pc c on c.phone = x.phone
   where x.phone ~ '^[6-9]\d{9}$'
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
                   where s.phone = c.phone and s.pet_id <> p.pet_id and s.sale_date >= m1 order by s.sale_date desc limit 1) b on true
   where c.pets between 2 and 9 and p.last_visit < m1 and p.last_visit >= t - 365;

  create index on _pn (phone);
  analyze _pn;
  -- churned: only numbers that are on no list now and were not worked as churned in the last 90 days
  insert into _pn
  select phone, 'churned', '', to_char(last_visit, 'YYYY-MM-DD') || '/' || to_char(mon, 'YYYY-MM-DD'), bucket, client_name, pet_name, unit,
         'Not visited for ' || days || ' days (last visit ' || to_char(last_visit, 'DD Mon YYYY') || ')' ||
         case when spend > 0 then ', spent Rs ' || to_char(round(spend), 'FM99,99,99,999') || ' so far' else '' end, null, spend
    from (select q.*, row_number() over (partition by unit order by (rb > per_unit / 4), spend desc, phone) rn
            from (select c.*, t - c.last_visit days, k.bucket, row_number() over (partition by c.unit, k.bucket order by c.spend desc, c.phone) rb
                    from _pc c cross join lateral (select case when t - c.last_visit > 365 then '365+' when t - c.last_visit > 180 then '180-365'
                                                               when t - c.last_visit > 90 then '90-180' else '60-90' end bucket) k
                   where c.last_visit <= t - 60 and c.unit is not null
                     and not exists (select 1 from _pn n where n.phone = c.phone)
                     and not exists (select 1 from paw.items i where i.phone = c.phone
                                       and (i.state <> 'closed' or (i.type = 'churned' and i.added_on > t - 90)))) q) r
    left join (select unit u, count(*) n from paw.items where type = 'churned' and added_on >= mon group by unit) w on w.u = r.unit      -- already added this week
   where rn <= per_unit - coalesce(w.n, 0);

  -- ---- 3. add the new ones (the same reason is never open twice, and never twice in one cycle)
  insert into paw.items (phone, type, pet_id, cycle, bucket, client_name, pet_name, unit, reason, due, score, added_on, bills_to, week_start)
  select n.phone, n.type, n.pet_id, n.cycle, n.bucket, n.client_name, n.pet_name, n.unit, n.reason, n.due, coalesce(n.score, 0), t, vb, mon
    from _pn n
   where not exists (select 1 from _blk b where b.phone = n.phone)
     and not exists (select 1 from paw.items i where i.phone = n.phone and i.type = n.type and i.pet_id = n.pet_id and i.state <> 'closed')
  on conflict (phone, type, pet_id, cycle) do nothing;
  get diagnostics n_new = row_count;

  -- ---- 4. Monday: last week's numbers go to the Dump (birthdays / vaccines still ahead stay); a new reason brings a number back
  drop table if exists _st;
  create temp table _st on commit drop as select distinct phone from paw.items where state = 'live'
                  and (week_start >= mon or (type in ('birthday', 'vaccine') and due >= mon));
  create index on _st (phone);
  analyze _st;
  update paw.items i set state = 'dump', dumped_on = t
   where i.state = 'live' and not exists (select 1 from _st s where s.phone = i.phone);
  get diagnostics n_dump = row_count;
  update paw.items i set state = 'live', dumped_on = null, week_start = mon
   where i.state = 'dump' and exists (select 1 from _st s where s.phone = i.phone);
  get diagnostics n_back = row_count;

  -- ---- 5. Runo calls since the number came on the list / into the Dump
  update paw.items i set calls_n = k.n, answered_n = k.ans, last_call_at = k.last_at, last_call_by = k.last_by
    from paw.items i2
    cross join lateral (select count(*)::int n, (count(*) filter (where c.answered))::int ans, max(c.call_at) last_at,
                               (array_agg(replace(coalesce(c.line, c.agent), 'Sanchu ', '') order by c.call_at desc))[1] last_by
                          from calldesk.calls c where c.phone = i2.phone and c.source = 'Runo' and c.direction = 'out'
                           and c.call_at >= coalesce(i2.dumped_on, i2.added_on) and c.call_at < t) k
   where i.id = i2.id and i2.state <> 'closed' and (i2.calls_n, i2.last_call_at) is distinct from (k.n, k.last_at);

  res := jsonb_build_object('today', t, 'vetbuddy_to', vb, 'left', n_closed, 'added', n_new, 'to_dump', n_dump, 'back_from_dump', n_back,
           'live', (select jsonb_object_agg(type, n) from (select type, count(*) n from paw.items where state = 'live' group by 1) x),
           'dump', (select count(*) from paw.items where state = 'dump'));
  insert into paw.runs (result) values (res);
  return res;
end $fn$;

-- ------------------------------------------------------------------ what the website may call
create or replace function paw.units_of(a lab.agents) returns text[] language sql immutable as $$
  select case when a.role = 'lead' or cardinality(a.units) = 0 then null else a.units end $$;

-- Sanchu Connect (p_state 'live') and Dump ('dump'). p_called = today's Runo outgoing numbers, filled in by the server.
create or replace function public.pd_list(p_state text default 'live', p_type text default null, p_unit text default null, p_bucket text default null,
                                          p_show text default 'all', p_q text default null, p_offset int default 0, p_limit int default 200,
                                          p_called text[] default '{}') returns jsonb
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
                                  callback_date cb from paw.notes where phone = g.phone order by created_at desc limit 1) x on true),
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

create or replace function paw.may_see(a lab.agents, p_phone text) returns boolean language sql stable security definer set search_path = paw, lab, public as $$
  select a.id is not null and (paw.units_of(a) is null
      or exists (select 1 from paw.items i where i.phone = p_phone and i.unit = any (a.units))
      or exists (select 1 from lab.board b where b.phone = p_phone and b.unit = any (a.units))) $$;

-- everything about one number: pets, vaccines, visits, calls, appointments, notes
create or replace function public.pd_contact(p_phone text) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, calldesk, public as $$
declare a lab.agents := lab.me(); t date := (now() at time zone 'Asia/Kolkata')::date;
begin
  if not coalesce(paw.may_see(a, p_phone), false) then raise exception 'not allowed' using errcode = '42501'; end if;
  return (with s as materialized (
      select paw.pet_no(client_id) pet_id, paw.pet_nm(patient_name) pet, v.* from vetbuddy.sales v where calldesk.norm_phone(client_phone) = p_phone),
    o as materialized (select coalesce(paw.pet_no(client_id), pet_key) pet_id, paw.pet_nm(pet_name) pet, p.* from vetbuddy.sales_old_pets p where phone = p_phone)
    select jsonb_build_object(
      'phone', p_phone,
      'client', coalesce((select client_name from s order by sale_date desc limit 1), (select client_name from o order by last_visit desc limit 1),
                         (select client_name from paw.items where phone = p_phone order by id desc limit 1)),
      'units', (select coalesce(jsonb_agg(distinct sales_unit), '[]') from s where sales_unit is not null),
      'first', least((select min(sale_date) from s), (select min(first_visit) from o)),
      'last', greatest((select max(sale_date) from s), (select max(last_visit) from o)),
      'spend', round(coalesce((select sum(amount) from s), 0) + coalesce((select sum(spend) from o), 0)),
      'pets', (select coalesce(jsonb_agg(to_jsonb(z) order by z.last desc nulls last), '[]') from (
          select k.pet_id, coalesce(n.pet, x.pet) as name, coalesce(n.species, x.species) species, coalesce(n.breed, x.breed) breed,
                 nullif(n.patient_gender, '---') sex, coalesce((select max(paw.dob(patient_dob_text)) from s where s.pet_id = k.pet_id), paw.dob(x.dob_text)) dob,
                 (select patient_weight_kg from s where s.pet_id = k.pet_id and patient_weight_kg > 0 order by sale_date desc limit 1) weight,
                 least((select min(sale_date) from s where s.pet_id = k.pet_id), x.first_visit) "first", greatest(n.sale_date, x.last_visit) "last",
                 (select count(distinct sale_date) from s where s.pet_id = k.pet_id) + coalesce(x.visit_days, 0) visits,
                 round(coalesce((select sum(amount) from s where s.pet_id = k.pet_id), 0) + coalesce(x.spend, 0)) spend,
                 exists (select 1 from calldesk.deceased_pets d where d.pet_id = k.pet_id) deceased
            from (select pet_id from s where pet_id is not null union select pet_id from o) k
            left join lateral (select * from s where s.pet_id = k.pet_id order by sale_date desc limit 1) n on true
            left join lateral (select * from o where o.pet_id = k.pet_id order by last_visit desc limit 1) x on true) z),
      'vaccines', (select coalesce(jsonb_agg(to_jsonb(z) order by z.d desc), '[]') from (
          select sale_date d, pet_id, pet, regexp_replace(item_name, '^Vaccination & Physical Examination\s*-\s*', '') item, sales_unit unit, doctor from s
           where (plan_category ilike 'vaccination%' or item_name ~* 'vaccin|nobivac') and item_name !~* 'advice'
          union all select last_vaccination, pet_id, pet, coalesce(last_vaccine, 'Vaccine') || ' (last one before 20 Dec 2025)', unit, null from o where last_vaccination is not null) z),
      'bills', (select coalesce(jsonb_agg(to_jsonb(z) order by z.d desc, z.invoice), '[]') from (
          select max(sale_date) d, invoice_no invoice, min(sales_unit) unit, string_agg(distinct pet, ', ') pets, string_agg(distinct nullif(trim(doctor), ''), ', ') doctor,
                 jsonb_agg(jsonb_build_object('item', regexp_replace(item_name, '^Vaccination & Physical Examination\s*-\s*', 'Vaccination - '), 'amount', round(amount)) order by amount desc nulls last) items,
                 round(sum(amount)) amount
            from s group by invoice_no, sales_unit order by 1 desc limit 40) z),
      'before', (select jsonb_build_object('visits', visit_days, 'spend', spend, 'from', first_date, 'to', last_date, 'services', last_services)
                   from vetbuddy.sales_old_summary where phone = p_phone),
      'appointments', (select coalesce(jsonb_agg(to_jsonb(z) order by z.d desc), '[]') from (
          select appt_date d, appt_time "time", status, appt_type "type", paw.pet_nm(pet) pet, clinic, cancel_reason from calldesk.appointments
           where calldesk.norm_phone(phone) = p_phone order by appt_date desc limit 10) z),
      'calls', (select coalesce(jsonb_agg(to_jsonb(z) order by z.call_at desc), '[]') from (
          select call_at, source, direction, status, answered, coalesce(talk_s, duration_s) secs, replace(coalesce(line, agent), 'Sanchu ', '') "by", notes, disposition
            from calldesk.calls where phone = p_phone order by call_at desc limit 15) z),
      'reasons', (select coalesce(jsonb_agg(jsonb_build_object('type', type, 'pet', pet_name, 'reason', reason, 'state', state) order by id), '[]')
                    from paw.items where phone = p_phone and state <> 'closed'),
      'notes', (select coalesce(jsonb_agg(jsonb_build_object('outcome', outcome, 'callback_date', callback_date, 'note', note, 'by', agent_name, 'at', created_at) order by created_at desc), '[]')
                  from paw.notes where phone = p_phone)));
end $$;

create or replace function public.pd_note_save(p_phone text, p_outcome text, p_callback date default null, p_note text default null) returns jsonb
language plpgsql volatile security definer set search_path = paw, lab, public as $$
declare a lab.agents := lab.me();
begin
  if not coalesce(paw.may_see(a, p_phone), false) then raise exception 'not allowed' using errcode = '42501'; end if;
  if coalesce(trim(p_outcome), '') = '' then raise exception 'Choose what happened on the call.'; end if;
  insert into paw.notes (phone, unit, outcome, callback_date, note, agent_id, agent_name)
  values (p_phone, (select unit from paw.items where phone = p_phone order by id desc limit 1), left(trim(p_outcome), 60), p_callback,
          nullif(left(trim(coalesce(p_note, '')), 1000), ''), a.id, a.name);
  return jsonb_build_object('ok', true);
end $$;

-- Home: the last day with VetBuddy data (normally yesterday), per unit
create or replace function public.pd_home() returns jsonb
language plpgsql stable security definer set search_path = paw, lab, calldesk, public as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date; d date;
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  us := paw.units_of(a);
  select max(sale_date) into d from vetbuddy.sales where sale_date between t - 30 and t - 1;
  return (with s as materialized (
      select upper(trim(sales_unit)) unit, invoice_no, calldesk.norm_phone(client_phone) phone, amount from vetbuddy.sales
       where sale_date = d and (us is null or upper(trim(sales_unit)) = any (us))),
    c as materialized (
      select phone, min(unit) unit, not (exists (select 1 from vetbuddy.sales o where calldesk.norm_phone(o.client_phone) = x.phone and o.sale_date < d)
                                      or exists (select 1 from vetbuddy.sales_old_summary o where o.phone = x.phone)) is_new
        from s x where phone is not null group by phone),
    ap as materialized (select upper(trim(clinic)) unit, status from calldesk.appointments where appt_date = d and (us is null or upper(trim(clinic)) = any (us))),
    b as materialized (                       -- came back from a PawDesk list or the Lab Desk with a bill that day
      select unit, phone from paw.items where state = 'closed' and closed_why = 'came' and visit_date = d and (us is null or unit = any (us))
      union select unit, coalesce(phone, vb_key) from lab.done where visit_date = d and (us is null or unit = any (us))),
    k as materialized (                       -- numbers on a PawDesk list or the Lab Desk that were called that day
      select distinct l.unit, l.phone
        from (select distinct phone from calldesk.calls where source = 'Runo' and direction = 'out' and call_at >= d and call_at < d + 1) q
        join (select unit, phone, added_on from paw.items where closed_on is null or closed_on >= d
              union all select unit, phone, first_report from lab.board) l on l.phone = q.phone
       where l.added_on <= d and (us is null or l.unit = any (us))),
    w as materialized (select upper(trim(sales_unit)) unit, sum(amount) amount from vetbuddy.sales where sale_date = d - 7 and (us is null or upper(trim(sales_unit)) = any (us)) group by 1),
    u as (select unit from s union select unit from ap union select unit from b union select unit from k)
    select jsonb_build_object(
      'today', t, 'day', d, 'me', jsonb_build_object('name', a.name, 'role', a.role, 'units', a.units),
      'units', coalesce((select jsonb_agg(jsonb_build_object('unit', u.unit,
          'bills', (select count(distinct invoice_no) from s where s.unit = u.unit),
          'revenue', (select round(coalesce(sum(amount), 0)) from s where s.unit = u.unit),
          'last_week', (select round(coalesce(sum(amount), 0)) from w where w.unit = u.unit),
          'new', (select count(*) from c where c.unit = u.unit and is_new), 'repeat', (select count(*) from c where c.unit = u.unit and not is_new),
          'appts', (select count(*) from ap where ap.unit = u.unit),
          'came', (select count(*) from ap where ap.unit = u.unit and status ~* 'check ?out|complete'),
          'noshow', (select count(*) from ap where ap.unit = u.unit and status ~* 'no.?show'),
          'cancelled', (select count(*) from ap where ap.unit = u.unit and status ~* 'cancel'),
          'called', (select count(*) from k where k.unit = u.unit),
          'back', (select count(distinct phone) from b where b.unit = u.unit)) order by u.unit) from u where u.unit is not null), '[]'),
      'calls', (select jsonb_build_object('n', count(*), 'answered', count(*) filter (where answered)) from calldesk.calls
                 where us is null and source = 'Runo' and direction = 'out' and call_at >= d and call_at < d + 1),
      'todo', jsonb_build_object(
          'lab', (select count(*) from lab.board where us is null or unit = any (us)),
          'connect', (select count(distinct phone) from paw.items where state = 'live' and (us is null or unit = any (us))),
          'dump', (select count(distinct phone) from paw.items where state = 'dump' and (us is null or unit = any (us))),
          'types', coalesce((select jsonb_object_agg(type, n) from (select type, count(distinct phone) n from paw.items
                       where state = 'live' and (us is null or unit = any (us)) group by type) z), '{}'))));
end $$;

revoke all on all functions in schema paw from public, anon, authenticated;
revoke all on function public.pd_list(text, text, text, text, text, text, int, int, text[]), public.pd_contact(text),
  public.pd_note_save(text, text, date, text), public.pd_home() from public;
grant execute on function public.pd_list(text, text, text, text, text, text, int, int, text[]), public.pd_contact(text),
  public.pd_note_save(text, text, date, text), public.pd_home() to anon, authenticated;      -- each one checks the login itself
grant usage on schema paw to vb_loader;                                                      -- the morning job
grant execute on function paw.refresh(date) to vb_loader;

-- first fill
select paw.refresh() as result;
commit;
notify pgrst, 'reload schema';

-- how many numbers are on each list now
select type as list, state, count(distinct phone) as numbers from paw.items where state <> 'closed' group by 1, 2 order by 1, 2;
