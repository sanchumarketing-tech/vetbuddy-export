-- =====================================================================
-- 79  PawDesk: Multiple pets, agents without Churned, the new Home (23 Dec 2026). Needs sql/78.
--   1. "Other pets" becomes "Multiple pets": a parent with 2 to 9 living pets, one line for each pet not seen for 60 days or more.
--      A pet already on No-show, Vaccine due or Birthday is not listed again, and nor is a High spender client.
--      These parents leave Churned. The old Other pets lines are closed.
--   2. Agents no longer get All clients or Churned (team leads keep everything).
--   3. Home gets: Runo calls by unit and line (yesterday, or the lead's dates), today's appointments by unit,
--      the Lab Desk by unit and each Sanchu Connect list's calls and returns. Today's calls are read live from the Runo sheet, not the database.
--   No bills, calls or notes are changed. Run once in pgAdmin on the Supabase database (F5). Safe to run again.
-- =====================================================================
do $$ begin
  if to_regprocedure('paw.appt_what(text,text)') is null then raise exception 'Run sql/78 first'; end if;
end $$;
begin;
set local statement_timeout = '15min';
set local client_min_messages = warning;

-- the unit of a Runo line: "Sanchu Adyar Petstore" -> ADYAR, "Sanchu Adyar VOW" -> CH VET ON WHEELS, "Sanchu Coimbatore 2" -> CBE VET ON WHEELS
create or replace function paw.runo_unit(p text) returns text language sql immutable as $$
  select case when p ~* 'adyar.*(vow|wheel)' then 'CH VET ON WHEELS' when p ~* 'coimbatore 2|cbe.*(vow|wheel)|coimbatore.*(vow|wheel)' then 'CBE VET ON WHEELS'
              when p ~* 'madurai.*(vow|wheel)' then 'MADURAI VET ON WHEELS'
              when p ~* 'adyar|palavakkam' then 'ADYAR' when p ~* 'anna ?nagar' then 'ANNA NAGAR' when p ~* 'velachery' then 'VELACHERY'
              when p ~* 'neelangarai' then 'NEELANGARAI' when p ~* 'valasaravakkam|vadapalani' then 'VALASARAVAKKAM' when p ~* 'madurai' then 'MADURAI'
              when p ~* 'coimbatore|cbe' then 'COIMBATORE' else 'OTHER' end $$;
create index if not exists calls_runo_at on calldesk.calls (call_at) where source = 'Runo';
alter table paw.items drop constraint if exists items_type_check;
alter table paw.items add constraint items_type_check check (type in ('birthday', 'high', 'vaccine', 'noshow', 'churned', 'otherpet', 'multi'));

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
                     and (i2.type not in ('otherpet', 'multi') or s.pet_id = i2.pet_id) order by s.sale_date limit 1) v on true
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
   where (h.abv > 10000 or h.top > 15000)                    -- any time (sql/78): no last-visit window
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
         coalesce(', ' || substring(x.appt_time from '(?i)\d{1,2}:\d{2}\s*[ap]m'), '') || coalesce(' (' || paw.appt_what(x.appt_type, x.complaint) || ')', '') || ', not rescheduled',
         x.appt_date, coalesce(c.spend, 0)
    from (select ap.*, calldesk.norm_phone(ap.phone) p10 from calldesk.appointments ap
           where ap.appt_date >= least(m1, t - 1) and ap.appt_date < t and ap.status ~* 'no.?show' and not paw.is_blr(ap.clinic)) y
    cross join lateral (select y.p10 phone, y.appt_id, y.appt_date, y.appt_time, y.appt_type, y.complaint, y.client, y.pet, y.clinic) x
    left join _pc c on c.phone = x.phone
   where x.phone ~ '^[6-9]\d{9}$'
     and not exists (select 1 from calldesk.deceased_pets d where d.pet_id = paw.pet_no(x.pet))
     and not exists (select 1 from _blk b where b.phone = x.phone)
     and not exists (select 1 from _ps s where s.phone = x.phone and s.sale_date >= x.appt_date)
     and not exists (select 1 from calldesk.appointments b where calldesk.norm_phone(b.phone) = x.phone and b.appt_id <> x.appt_id
                        and b.appt_date >= x.appt_date and coalesce(b.status, '') !~* 'cancel|no.?show')
   order by x.phone, x.appt_date desc, x.appt_id;

  -- Multiple pets (sql/79): a parent with 2 to 9 living pets; one line for each pet not seen for 60 days or more.
  -- A pet already on No-show, Vaccine due or Birthday is not listed again, and nor is a High spender client.
  insert into _pn
  select p.phone, 'multi', p.pet_id, to_char(p.last_visit, 'YYYY-MM-DD'), null, c.client_name, p.pet_name, c.unit,
         coalesce(p.pet_name, 'This pet') || ' last came on ' || to_char(p.last_visit, 'DD Mon YYYY') || ', one of ' || c.pets || ' pets (' || nm.names || ')' ||
         coalesce('; ' || b.sib, ''), null, p.spend
    from _pc c join _pp p on p.phone = c.phone
    cross join lateral (select string_agg(coalesce(z.pet_name, 'no name'), ', ' order by z.last_visit desc) names from _pp z where z.phone = c.phone) nm
    left join lateral (select coalesce(s.pet_name, 'another pet') || ' came on ' || to_char(s.last_visit, 'DD Mon YYYY') sib from _pp s
                        where s.phone = c.phone and s.pet_id <> p.pet_id and s.last_visit > p.last_visit order by s.last_visit desc limit 1) b on true
   where c.pets between 2 and 9 and p.last_visit <= t - 60
     and not exists (select 1 from _pn n where n.phone = p.phone and (n.type = 'high' or (n.type in ('noshow', 'vaccine', 'birthday') and n.pet_id = p.pet_id)))
     and not exists (select 1 from paw.items i where i.phone = p.phone and i.state <> 'closed' and (i.type = 'high' or (i.type in ('noshow', 'vaccine', 'birthday') and i.pet_id = p.pet_id)));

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
  delete from paw.items i where i.type = 'multi' and i.state = 'live'            -- a pet on No-show / Vaccine / Birthday, or a High spender, is not repeated (sql/79)
     and exists (select 1 from paw.items x where x.phone = i.phone and x.state <> 'closed' and (x.type = 'high' or (x.type in ('noshow', 'vaccine', 'birthday') and x.pet_id = i.pet_id)));
  delete from paw.items i where i.type = 'churned' and i.state = 'live'          -- Churned = no other reason to call (sql/78)
     and exists (select 1 from paw.items x where x.phone = i.phone and x.type <> 'churned' and x.state <> 'closed');
  update paw.items i set kind = k.kind, bucket = k.bucket, reason = k.reason from _lk k
   where k.phone = i.phone and i.type = 'churned' and i.state <> 'closed' and (i.kind, i.bucket, i.reason) is distinct from (k.kind, k.bucket, k.reason);
  update paw.items i set kind = paw.appt_kind(a.appt_type, a.complaint)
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

create or replace function public.pd_day(p_part text default 'small', p_score text default null, p_id bigint default null) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public set jit = off as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date;
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  us := paw.units_of(a);
  if p_part = 'churned' and a.role <> 'lead' then              -- agents do not see Churned (sql/79)
    return jsonb_build_object('ver', (select max(id) from paw.runs), 'n', 0, 'score', null, 'id', null, 'rows', '[]'::jsonb);
  end if;
  if p_part = 'churned' then
    return (with x as materialized (
        select * from paw.items where state = 'live' and type = 'churned' and (us is null or unit = any (us)) and (p_id is null or (score, id) < (p_score::numeric, p_id))
         order by score desc, id desc limit 8000)
      select jsonb_build_object('ver', (select max(id) from paw.runs), 'n', count(*), 'score', min(x.score)::text, 'id', (array_agg(x.id order by x.score, x.id))[1],
        'rows', coalesce(jsonb_agg(jsonb_build_array(x.phone, x.client_name, x.unit, x.place, x.state, v.visits, x.calls_n, x.answered_n, x.last_call_at, x.last_call_by,
           jsonb_build_array(jsonb_build_array(x.type, x.pet_name, x.reason, x.due, x.bucket, x.kind, x.score, x.unit)), v.last_visit)), '[]'))
      from x left join paw.visits v on v.phone = x.phone);
  end if;
  return (with i as materialized (select * from paw.items where state <> 'closed' and not (state = 'live' and type = 'churned') and (us is null or unit = any (us)))
    select jsonb_build_object('ver', (select max(id) from paw.runs), 'today', t, 'vetbuddy_to', (select result ->> 'vetbuddy_to' from paw.runs order by id desc limit 1),
      'churned', case when a.role = 'lead' then (select count(*) from paw.items where state = 'live' and type = 'churned' and (us is null or unit = any (us))) else 0 end,
      'appts', coalesce((select jsonb_object_agg(p, d) from (select calldesk.norm_phone(phone) p, min(appt_date) d from calldesk.appointments
                  where appt_date between t and t + 30 and coalesce(status, '') !~* 'cancel|no.?show' and calldesk.norm_phone(phone) is not null group by 1) q
                  where exists (select 1 from paw.items z where z.phone = q.p and z.state <> 'closed' and (us is null or z.unit = any (us)))), '{}'),
      'rows', coalesce((select jsonb_agg(r) from (
          select jsonb_build_array(i.phone, (array_agg(i.client_name order by i.id desc))[1], (array_agg(i.unit order by i.id desc))[1], max(i.place), i.state, max(v.visits),
             max(i.calls_n), max(i.answered_n), max(i.last_call_at), (array_agg(i.last_call_by order by i.last_call_at desc nulls last))[1],
             jsonb_agg(jsonb_build_array(i.type, i.pet_name, i.reason, i.due, i.bucket, i.kind, i.score, i.unit) order by i.due nulls last, i.id), max(v.last_visit)) r
            from i left join paw.visits v on v.phone = i.phone group by i.phone, i.state) y), '[]')));
end $$;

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
      'connect', (with k as materialized (select phone, bool_or(answered) ok from calldesk.calls where source = 'Runo' and direction = 'out' and call_at >= rf and call_at < re + 1 group by phone)
        select jsonb_build_object(
          'lists', coalesce((select jsonb_agg(to_jsonb(z)) from (select unit, type, n from paw.counts where state = 'live' and unit <> '*' and type <> '' and kind = '' and bucket = ''
                        and (us is null or unit = any (us)) and (a.role = 'lead' or type <> 'churned')) z), '[]'),
          'called', coalesce((select jsonb_agg(to_jsonb(z)) from (select i.unit, i.type, count(distinct i.phone) n, count(distinct i.phone) filter (where k.ok) ok
                        from paw.items i join k on k.phone = i.phone where (i.state <> 'closed' or i.closed_on > rf) and i.added_on <= re
                         and (us is null or i.unit = any (us)) and (a.role = 'lead' or i.type <> 'churned') group by 1, 2) z), '[]'),
          'back', coalesce((select jsonb_agg(to_jsonb(z)) from (select unit, type, count(distinct phone) n from paw.items
                        where state = 'closed' and closed_why = 'came' and visit_date between rf and re and (us is null or unit = any (us)) and (a.role = 'lead' or type <> 'churned') group by 1, 2) z), '[]'))),
      'todo', jsonb_build_object(
          'lab', (select count(*) from lab.board where us is null or unit = any (us)),
          'connect', (select count(distinct phone) from paw.items where state = 'live' and (us is null or unit = any (us)) and (a.role = 'lead' or type <> 'churned')),
          'dump', (select count(distinct phone) from paw.items where state = 'dump' and (us is null or unit = any (us))),
          'types', coalesce((select jsonb_object_agg(type, n) from (select type, count(distinct phone) n from paw.items
                       where state = 'live' and (us is null or unit = any (us)) and (a.role = 'lead' or type <> 'churned') group by type) z), '{}'))));
end $$;

revoke all on function public.pd_day(text, text, bigint), public.pd_overview(date, date) from public;
grant execute on function public.pd_day(text, text, bigint), public.pd_overview(date, date) to anon, authenticated;      -- they check the login themselves

-- the old Other pets lines make way for Multiple pets
update paw.items set state = 'closed', closed_on = (now() at time zone 'Asia/Kolkata')::date, closed_why = 'replaced' where type = 'otherpet' and state <> 'closed';
select paw.refresh() as result;
commit;
notify pgrst, 'reload schema';

select coalesce(type, 'ALL CLIENTS') as list, coalesce(kind, case when type is null then '' else 'total' end) as split, count(distinct phone) as clients
  from paw.items where state = 'live' group by grouping sets ((), (type), (type, kind)) having not (grouping(kind) = 0 and max(kind) is null) order by type nulls first, clients desc;
