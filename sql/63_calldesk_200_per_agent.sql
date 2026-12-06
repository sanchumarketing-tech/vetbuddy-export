-- =====================================================================
-- 63  Call Desk: 200 numbers per agent (mandatory) + called numbers rest 7 days (6 Dec 2026)
--   Reasons: as in the 'Customer follow-up calling segments' doc (= sql/58 + sql/62, unchanged).
--   1. Every active agent's daily target = 200.
--   2. 200 is mandatory: an agent whose own units run out of numbers gets the left-over numbers of the other units
--      (own-unit numbers always come first; most urgent first). Before, such an agent simply stayed short.
--   3. A number rests 7 days after it is CALLED (outgoing call in the logs, or marked called / reached / closed):
--      called 1 Dec -> back from 8 Dec. Numbers that were on a list but not called can come back.
--      Bath / haircut / multi-pet / churned / lapsed keep the doc's 20-day rule.
--   Run in pgAdmin (F5). Changes the functions only; applies from the next list build.
--   To top up TODAY's lists after this, run sql/63_topup_today.sql.   Undo: sql/63_undo.sql
-- =====================================================================
begin;
set local statement_timeout = '5min';

update calldesk.agents set daily_target = 200
 where active and role = 'agent' and daily_target is distinct from 200;

CREATE OR REPLACE FUNCTION calldesk.build_list(p_day date DEFAULT NULL::date, p_rebuild boolean DEFAULT false)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'calldesk', 'public'
AS $function$
declare
  d        date := coalesce(p_day, calldesk.today());
  r        record;
  a        int;
  stats    jsonb;
  capacity int;
  dropped  int := 0;
begin
  perform calldesk.refresh_status(d - 14);
  if p_rebuild then
    delete from calldesk.queue where list_date = d and dialed_at is null and called_at is null and outcome is null and note is null;
    update calldesk.queue set superseded = false
     where list_date between d - 7 and d - 1 and superseded
       and not exists (select 1 from calldesk.queue x where x.list_date = d and x.phone = queue.phone);
  elsif exists (select 1 from calldesk.queue where list_date = d) then
    return jsonb_build_object('day', d, 'skipped', 'list already built (use p_rebuild => true)');
  end if;
  create temp table t_pet on commit drop as
  select distinct on (s.pet_id) s.*, m.first_visit_date, m.client_visit_count, m.first_bathing_visit, m.bathing_visit_count, m.first_haircut_visit, m.haircut_visit_count, m.total_client_revenue,
         m.last_service_name, m.last_bathing_visit, m.last_haircut_visit, m.last_vaccination_visit,
         m.last_consultation_visit
  from (select substring(client_id from '\(([^)]*)\)') pet_id, client_name, calldesk.norm_phone(client_phone) phone,
               patient_name pet_name, species, breed, sales_unit unit, sale_date last_visit
          from vetbuddy.sales
         where client_id is not null and sale_date >= d - 760 and sale_date < d) s   -- 4 Dec 2026: 2 years + margin (was 460 days); older customers: churned rule
  left join vetbuddy.mv_pbi_pet m on m.pet_id_no = s.pet_id
  where s.phone is not null and s.pet_id is not null
  order by s.pet_id, s.last_visit desc;
  create index on t_pet (pet_id);
  create index on t_pet (phone);
  -- deceased pets (VetBuddy, loaded every morning): no reasons, no pet cards (23 Nov 2026)
  delete from t_pet p where exists (select 1 from calldesk.deceased_pets x where x.pet_id = p.pet_id);
  create temp table t_cand (phone text, client text, unit text, pet_id text, pet text,
                            type text, rank int, label text, due date, score numeric) on commit drop;
  
  insert into t_cand
  select calldesk.norm_phone(ap.phone), ap.client, upper(ap.clinic), null, ap.pet, 'appt_tomorrow', 2,
         'Appointment tomorrow ' || coalesce(substring(ap.appt_time from '\d{1,2}:\d{2}\s*[ap]m'), '') ||
         coalesce(' - ' || nullif(ap.appt_type, ''), '') || ' - confirm', ap.appt_date, 0
  from calldesk.appointments ap
  where ap.appt_date = d + 1 and coalesce(ap.status, '') !~* 'cancel|no.?show'
    and calldesk.norm_phone(ap.phone) is not null;
  insert into t_cand
  select calldesk.norm_phone(ap.phone), ap.client, upper(ap.clinic), null, ap.pet, 'appt_missed', 3,
         case when ap.status ~* 'no.?show' then 'No-show' else 'Cancelled' end || ' appointment on ' ||
         to_char(ap.appt_date, 'DD Mon') || coalesce(' (' || nullif(ap.cancel_reason, '') || ')', '') || ' - rebook',
         ap.appt_date, 0
  from calldesk.appointments ap
  where ap.appt_date between d - 2 and d - 1 and ap.status ~* 'cancel|no.?show'
    and calldesk.norm_phone(ap.phone) is not null
    and not exists (select 1 from calldesk.appointments b where calldesk.norm_phone(b.phone) = calldesk.norm_phone(ap.phone)
                     and b.appt_date >= ap.appt_date and b.appt_id <> ap.appt_id and coalesce(b.status, '') !~* 'cancel|no.?show')
    and not exists (select 1 from t_pet p where p.phone = calldesk.norm_phone(ap.phone) and p.last_visit >= ap.appt_date)
    -- spoken to after the no-show (a real conversation, 15+ seconds): not called again for it
    and not exists (select 1 from calldesk.calls k where k.phone = calldesk.norm_phone(ap.phone) and k.answered and k.call_at >= ap.appt_date::timestamp);
  -- 4 Dec 2026: appointment scheduling follow-up - 10 days before (confirm) and 10 days after (how was it / next booking)
  insert into t_cand
  select calldesk.norm_phone(ap.phone), ap.client, upper(ap.clinic), null, ap.pet, 'appt_reminder', 4,
         'Appointment in 10 days - ' || to_char(ap.appt_date, 'DD Mon') || coalesce(' ' || substring(ap.appt_time from '\d{1,2}:\d{2}\s*[ap]m'), '') ||
         coalesce(' - ' || nullif(ap.appt_type, ''), '') || '. Confirm the appointment; set a call-back if they want to be reminded again.',
         ap.appt_date, 0
  from calldesk.appointments ap
  where ap.appt_date = d + 10 and coalesce(ap.status, '') !~* 'cancel|no.?show' and calldesk.norm_phone(ap.phone) is not null;
  insert into t_cand
  select calldesk.norm_phone(ap.phone), ap.client, upper(ap.clinic), null, ap.pet, 'appt_after', 9,
         -- 5 Dec 2026: say what was done at the appointment (agents read 'no visit since' as 'did not come')
         case when sv.done is not null
              then 'Came for the appointment on ' || to_char(ap.appt_date, 'DD Mon') || coalesce(' (' || nullif(ap.appt_type, '') || ')', '') ||
                   ' - ' || sv.done || '. That was 10 days ago; no visit after it. Ask how the pet is and book the next visit.'
              else 'Appointment on ' || to_char(ap.appt_date, 'DD Mon') || coalesce(' (' || nullif(ap.appt_type, '') || ')', '') ||
                   ' - no bill on that day and no visit since. Ask how the pet is and book the next visit.' end,
         ap.appt_date, 0
  from calldesk.appointments ap
  left join lateral (select string_agg(distinct coalesce(nullif(s.plan_subcategory, ''), left(s.item_name, 30)), ', ') done
                       from vetbuddy.sales s where calldesk.norm_phone(s.client_phone) = calldesk.norm_phone(ap.phone)
                        and s.sale_date = ap.appt_date) sv on true
  where ap.appt_date = d - 10 and coalesce(ap.status, '') !~* 'cancel|no.?show' and calldesk.norm_phone(ap.phone) is not null
    and not exists (select 1 from calldesk.appointments b where calldesk.norm_phone(b.phone) = calldesk.norm_phone(ap.phone)
                     and b.appt_date > ap.appt_date and coalesce(b.status, '') !~* 'cancel|no.?show')
    and not exists (select 1 from t_pet p where p.phone = calldesk.norm_phone(ap.phone) and p.last_visit > ap.appt_date);
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'post_surgery', 4,
         'Post-surgery check, day ' || (d - s.sale_date) || ' (surgery ' || to_char(s.sale_date, 'DD Mon') || ')',
         s.sale_date, 0
  from (select distinct substring(client_id from '\(([^)]*)\)') pet_id, sale_date
          from vetbuddy.sales
         where plan_subcategory ilike 'surgery' and sale_date = d - 3) s   -- 4 Dec 2026: 3 days after surgery (was day 2 and 7)
  join t_pet p on p.pet_id = s.pet_id;
  insert into t_cand
  select coalesce(calldesk.norm_phone(rm.phone), p.phone), coalesce(nullif(rm.client, ''), p.client_name),
         coalesce(p.unit, upper(rm.clinic)), rm.patient_id, rm.pet,
         case when rm.purpose ~* 'vaccin|booster|rabies|dhpp|tri ?cat|arv|lepto|kennel|corona' then 'vaccine_due'
              when rm.purpose ~* 'review|follow' then 'review_due'
              when rm.purpose ~* 'hair ?cut|trim|styl' then 'haircut_due' when rm.purpose ~* 'bath|groom|spa|nail|hygien' then 'bath_due'
              when rm.purpose ~* 'report' then 'report_ready'
              else 'reminder' end,
         case when rm.purpose ~* 'hair ?cut|trim|styl' then 8 when rm.purpose ~* 'bath|groom|spa|nail|hygien' then 7 else 5 end,
         case when rm.purpose ~* 'vaccin|booster|rabies|dhpp|tri ?cat|arv|lepto|kennel|corona' then 'Vaccine due '
              when rm.purpose ~* 'review|follow' then 'Review due '
              when rm.purpose ~* 'hair ?cut|trim|styl' then 'Haircut due ' when rm.purpose ~* 'bath|groom|spa|nail|hygien' then 'Bath due '
              when rm.purpose ~* 'report' then 'Report ready to collect '
              else 'Reminder due ' end || 'on ' || to_char(rm.due, 'DD Mon') || ' (' || rm.purpose || ') - reminder set in VetBuddy by the clinic. Ask to book it.',
         rm.due, -(rm.due - d)
  from calldesk.reminders rm
  left join t_pet p on p.pet_id = rm.patient_id
  where coalesce(calldesk.norm_phone(rm.phone), p.phone) is not null
    and (   -- 4 Dec 2026: vaccines - 5 days before, on the day, the next day and the 3rd day
            (rm.purpose ~* 'vaccin|booster|rabies|dhpp|tri ?cat|arv|lepto|kennel|corona' and (d - rm.due) in (-5, 0, 1, 3)
             and not exists (select 1 from t_pet v where v.phone = coalesce(calldesk.norm_phone(rm.phone), p.phone) and v.last_visit >= rm.due - 5
                              and v.last_vaccination_visit >= rm.due - 5))
         or (rm.purpose !~* 'vaccin|booster|rabies|dhpp|tri ?cat|arv|lepto|kennel|corona' and rm.due between d - 1 and d + 1
             and not exists (select 1 from calldesk.calls k where k.phone = coalesce(calldesk.norm_phone(rm.phone), p.phone)
                             and k.call_at >= (rm.due - 3)::timestamp)));
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'bath_due', 7,
         'Bath due - last bath was on ' || to_char(p.last_bathing_visit, 'DD Mon YYYY') || ' (' || (d - p.last_bathing_visit) || ' days ago) and no visit since' ||
         case when coalesce(p.bathing_visit_count, 0) >= 2 then ' (' || p.bathing_visit_count || ' baths so far)' else '' end ||
         '. A bath is due after 60 days. Ask to book a bath.',
         p.last_bathing_visit + 60, -(d - p.last_bathing_visit)
  from t_pet p
  where p.last_visit <= p.last_bathing_visit and d - p.last_bathing_visit > 60 and d - p.last_bathing_visit <= 730;   -- 4 Dec 2026: over 60 days
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'haircut_due', 8,
         'Haircut due - last haircut was on ' || to_char(p.last_haircut_visit, 'DD Mon YYYY') || ' (' || (d - p.last_haircut_visit) || ' days ago) and no visit since' ||
         case when coalesce(p.haircut_visit_count, 0) >= 2 then ' (' || p.haircut_visit_count || ' haircuts so far)' else '' end ||
         '. A haircut is due after 90 days. Ask to book a haircut.',
         p.last_haircut_visit + 90, -(d - p.last_haircut_visit)
  from t_pet p
  where p.last_visit <= p.last_haircut_visit and d - p.last_haircut_visit > 90 and d - p.last_haircut_visit <= 730;   -- 4 Dec 2026: over 90 days
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'consult_followup', 9,
         'Follow-up after the consultation on ' || to_char(p.last_consultation_visit, 'DD Mon') || ' - no visit since. Ask how the pet is doing now and whether the treatment helped; offer a review visit if needed.',
         p.last_consultation_visit + 3, 0
  from t_pet p
  where p.last_consultation_visit = d - 3 and p.last_visit <= p.last_consultation_visit;   -- 4 Dec 2026: 3 days after (was 7-9)
  
  insert into t_cand
  select calldesk.norm_phone(l.phone), l.name, upper(l.unit), null, null, 'lead', 11,
         'Enquiry' || coalesce(': ' || nullif(l.purpose, ''), '') || ' (' || to_char(l.created_at, 'DD Mon') || ')',
         l.created_at::date, 0
  from calldesk.leads l
  where l.created_at >= (d - 2)::timestamp and l.created_at < d::timestamp
    and coalesce(l.status, '') !~* 'book|convert|closed|visited|done'
    and calldesk.norm_phone(l.phone) is not null;
  
  create temp table t_ext on commit drop as
  select z.pet_id,
         max(case when z.patient_dob_text ~ '^[A-Z][a-z]{2}, \d{2} \d{4}$' then to_date(z.patient_dob_text, 'Mon, DD YYYY') end) as dob,
         max(z.sale_date) filter (where z.item_name ~* 'deworming' and z.item_name !~* 'advice') as last_deworm,
         max(z.sale_date) filter (where z.item_name ~* 'tick' and z.plan_category ilike 'laborator%') as last_tick,
         max(z.sale_date) filter (where z.plan_category ilike 'laborator%' or z.plan_subcategory ilike 'health check%') as last_lab,
         (array_agg(z.item_name order by z.sale_date desc) filter (where z.plan_category ilike 'vaccination%' and z.item_name ilike 'Vaccination &%'))[1] as last_vac_item,
         max(z.sale_date) filter (where z.plan_category ilike 'vaccination%' and z.item_name ilike 'Vaccination &%') as last_vac,
         count(distinct z.sale_date) filter (where z.item_name ~* 'post bite' and z.sale_date >= d - 35) as pb_n,
         max(z.sale_date) filter (where z.plan_subcategory ilike 'holiday boarding') as last_board,
         min(z.sale_date) filter (where z.item_name ~* 'post bite' and z.sale_date >= d - 35) as pb_first,
         (array_agg(z.item_name order by z.sale_date desc) filter (where z.item_name ~* '^Vaccination & Physical Examination' and z.item_name ~* 'DHPP|TRI ?Cat'))[1] as core_item,
         max(z.sale_date) filter (where z.item_name ~* '^Vaccination & Physical Examination' and z.item_name ~* 'DHPP|TRI ?Cat') as core_date,
         (array_agg(z.item_name order by z.sale_date desc) filter (where z.item_name ~* '^Vaccination & Physical Examination - Anti Rabies' and z.item_name !~* 'post bite'))[1] as rab_item,
         max(z.sale_date) filter (where z.item_name ~* '^Vaccination & Physical Examination - Anti Rabies' and z.item_name !~* 'post bite') as rab_date
  from (select substring(client_id from '\(([^)]*)\)') as pet_id, patient_dob_text, sale_date, item_name, plan_category, plan_subcategory
          from vetbuddy.sales where client_id is not null and sale_date >= d - 460 and sale_date < d) z
  group by z.pet_id;
  create index on t_ext (pet_id);
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'rabies_course', 4,
         'Anti-rabies (post bite) course: dose ' || (e.pb_n + 1) || ' of 5 due on ' || to_char(e.pb_first + (array[3,7,14,28])[e.pb_n], 'DD Mon') ||
         ' (course started ' || to_char(e.pb_first, 'DD Mon') || ', ' || e.pb_n || case when e.pb_n = 1 then ' dose' else ' doses' end || ' given)',
         e.pb_first + (array[3,7,14,28])[e.pb_n], d - (e.pb_first + (array[3,7,14,28])[e.pb_n])
  from t_pet p join t_ext e using (pet_id)
  where e.pb_n between 1 and 4
    and d between e.pb_first + (array[3,7,14,28])[e.pb_n] - 1 and e.pb_first + (array[3,7,14,28])[e.pb_n] + 7;
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'vaccine_course', case when v.nxt ~* 'annual' then 6 else 5 end,
         'Next vaccine due ' || to_char(v.due, 'DD Mon') || ': ' || v.nxt || ' (last: ' || regexp_replace(v.last_item, '^Vaccination & Physical Examination\s*-\s*', '') || ' on ' || to_char(v.last_date, 'DD Mon YYYY') || ')',
         v.due, d - v.due
  from t_pet p join t_ext e using (pet_id)
  cross join lateral (
    -- vaccine chart (20 Nov 2026): Primary 45 d -> 1st booster 66 d -> 2nd booster (+ARV) 90 d -> 3rd booster 111 d -> Annual at 1 year -> every year;
    -- unvaccinated pets: UV -> UV booster 21 days later -> Annual; Anti Rabies: Primary 90 d -> Booster 111 d -> Annual
    select x.last_item, x.last_date, x.nxt,
           greatest(coalesce(case when e.dob < x.last_date then e.dob + x.age end, x.last_date + x.gap), x.last_date + x.min_gap) as due
      from (
        select e.core_item last_item, e.core_date last_date,
               case when e.core_item ~* 'DHPP' then 'DHPPIL' else 'TRI Cat' end ||
               case when e.core_item ~* 'uv\s*-\s*booster' then ' + ARV (Annual)'
                    when e.core_item ~* '\(\s*uv\s*\)' then ' + ARV (UV - Booster)'
                    when e.core_item ~* 'primary' then ' (1st booster)'
                    when e.core_item ~* '1st booster' then ' + ARV (2nd booster)'
                    when e.core_item ~* '2nd booster' then ' + ARV (3rd booster)'
                    else ' + ARV (Annual)' end as nxt,
               case when e.core_item ~* 'uv' then null when e.core_item ~* 'primary' then 66 when e.core_item ~* '1st booster' then 90
                    when e.core_item ~* '2nd booster' then 111 when e.core_item ~* '3rd booster' then 365 end as age,
               case when e.core_item ~* 'uv\s*-\s*booster' then 344 when e.core_item ~* '\(\s*uv\s*\)' then 21 when e.core_item ~* 'primary' then 21
                    when e.core_item ~* '1st booster' then 24 when e.core_item ~* '2nd booster' then 21 when e.core_item ~* '3rd booster' then 254 else 365 end as gap,
               case when e.core_item ~* 'annual' then 300 when e.core_item ~* '3rd booster|uv\s*-\s*booster' then 120 else 14 end as min_gap
         where e.core_item is not null
        union all
        select e.rab_item, e.rab_date,
               'Anti Rabies (' || case when e.rab_item ~* 'primary' then 'Booster' else 'Annual' end || ')',
               case when e.rab_item ~* 'primary' then 111 when e.rab_item ~* 'booster' then 365 end,
               case when e.rab_item ~* 'primary' then 21 when e.rab_item ~* 'booster' then 254 else 365 end,
               case when e.rab_item ~* 'annual' then 300 when e.rab_item ~* 'booster' then 120 else 14 end
         where e.rab_item is not null
           -- the core course already carries ARV from the 2nd booster: no separate rabies call then
           and not (e.core_item ~* 'ARV' and e.core_date >= e.rab_date)) x) v
  where (d - v.due) in (-5, 0, 1, 3);   -- 4 Dec 2026: 5 days before, on the day, the next day, the 3rd day (was -3/-7 .. +30)
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'deworm_due', 6,
         'Deworming due on ' || to_char(e.last_deworm + iv.days, 'DD Mon') || ' - last deworming was on ' || to_char(e.last_deworm, 'DD Mon') || '; deworming is needed ' || iv.txt || '. Ask to book the deworming.', e.last_deworm + iv.days, d - (e.last_deworm + iv.days)
  from t_pet p join t_ext e using (pet_id)
  cross join lateral (select 90 as days, 'every 3 months' as txt) iv   -- 4 Dec 2026: once every 3 months
  where d between e.last_deworm + iv.days - 3 and e.last_deworm + iv.days + 30;
  insert into t_cand
  select calldesk.norm_phone(lb.phone), lb.client_name, lb.unit, lb.pet_id, lb.pet_name, 'tick_recheck', 5,
         'Tick fever report ABNORMAL on ' || to_char(lb.last_report, 'DD Mon') || coalesce(' (' || left(lb.tests, 80) || ')', '') ||
         ' - pet not back yet. Ask how the pet is and advise a review / re-test.',
         lb.last_report, -(d - lb.last_report)
  from lab.board lb   -- 4 Dec 2026: abnormal reports only (Lab Desk board = reports with no visit since)
  where lb.tests ~* 'tick|ehrlich|babes|anaplas|hepatozo|rickett' and lb.last_report >= d - 60
    and calldesk.norm_phone(lb.phone) is not null;
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'sibling_vaccine', 9,
         'Vaccination check: no vaccine with us since ' || to_char(greatest(d - 365, date '2025-12-20'), 'Mon YYYY') || ', but ' || sb.pet_name || ' (same owner) was vaccinated on ' || to_char(sb.last_vaccination_visit, 'DD Mon'),
         sb.last_vaccination_visit, coalesce(p.total_client_revenue, 0)
  from t_pet p
  join lateral (select o.pet_name, o.last_vaccination_visit from t_pet o where o.phone = p.phone and o.pet_id <> p.pet_id
                 and o.last_vaccination_visit >= d - 90 order by o.last_vaccination_visit desc limit 1) sb on true
  where p.last_vaccination_visit is null and p.last_visit >= d - 180 and p.species ~* 'canine|feline|dog|cat';
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'birthday', 10,
         'Birthday on ' || to_char(e.dob, 'DD Mon') || ' (turning ' || (extract(year from d)::int - extract(year from e.dob)::int) || ') - wish them, offer a birthday groom / health check',
         d, coalesce(p.total_client_revenue, 0)
  from t_pet p join t_ext e using (pet_id)
  where e.dob is not null and p.last_visit >= d - 180 and extract(year from e.dob) < extract(year from d)
    and to_char(e.dob, 'MMDD') between to_char(d, 'MMDD') and to_char(d + 3, 'MMDD');
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'senior_check', 11,
         'Senior ' || sr.kind || ' (' || ((d - e.dob) / 365) || ' yrs, senior from ' || sr.yrs || '): ' ||
         case when e.last_lab is null then 'no health check or lab test with us in the last 6 months' else 'last health check / lab on ' || to_char(e.last_lab, 'DD Mon') end || ' - offer a senior check-up',
         d, coalesce(p.total_client_revenue, 0)
  from t_pet p join t_ext e using (pet_id)
  left join lateral (select nullif(regexp_replace(b.obase_weight::text, '[^0-9.]', '', 'g'), '')::numeric w
                       from vetbuddy.ref_breed_obase b where lower(trim(b.breed)) = lower(trim(p.breed)) limit 1) bw on true
  cross join lateral (select case when p.species ~* 'feline|cat' then 10
                                  when p.species ~* 'canine|dog' then case when bw.w >= 48 then 5 when bw.w >= 30 then 6 when bw.w < 13 then 8 else 7 end end as yrs,
                             case when p.species ~* 'feline|cat' then 'cat'
                                  when bw.w >= 48 then 'giant-breed dog' when bw.w >= 30 then 'large-breed dog' when bw.w < 13 then 'small-breed dog' else 'dog' end as kind) sr
  where sr.yrs is not null and e.dob is not null and d - e.dob >= sr.yrs * 365
    and p.last_visit between d - 365 and d - 30 and (e.last_lab is null or e.last_lab < d - 180);
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'vaccine_never', 11,
         'Grooming regular (' || p.bathing_visit_count || ' baths), no vaccination with us since ' || to_char(greatest(d - 365, date '2025-12-20'), 'Mon YYYY') || ' - check vaccine and deworming status',
         d, coalesce(p.total_client_revenue, 0)
  from t_pet p
  where coalesce(p.bathing_visit_count, 0) >= 2 and p.last_bathing_visit >= d - 120 and p.last_vaccination_visit is null
    and p.species ~* 'canine|feline|dog|cat';
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'boarding_holiday', 10,
         h.name || ' from ' || to_char(h.starts, 'DD Mon') || ' - boarded with us in last year''s ' || h.name || ' - offer to book boarding early',
         h.starts, coalesce(p.total_client_revenue, 0)
  from t_pet p join t_ext e using (pet_id)
  join calldesk.holidays h on d between h.starts - 21 and h.starts - 7
  where e.last_board is not null
    -- 4 Dec 2026: only customers who boarded in the same holiday period last year
    and exists (select 1 from vetbuddy.sales s where s.plan_subcategory ilike 'holiday boarding'
                  and s.sale_date between h.starts - 365 - 7 and h.starts - 365 + 14
                  and substring(s.client_id from '\(([^)]*)\)') = p.pet_id);
  -- Sanchu's Elite Grooming Club: Bath (Rs 1,500 = 6 free baths) / Full Groom (Rs 2,500 = 6 baths + 2 haircuts), 3 months, per pet
  create temp table t_sub on commit drop as
  with s as (select substring(client_id from '\(([^)]*)\)') as pet_id, sale_date, item_name from vetbuddy.sales
              where client_id is not null and sale_date >= d - 200 and sale_date < d
                and item_name in ('Bath Subscription Plan', 'Bath & Haircut Subscription Plan', 'Subscription Bath', 'Subscription Haircut')),
       b as (select distinct on (pet_id) pet_id, sale_date as bought, item_name as plan from s where item_name like '%Plan' order by pet_id, sale_date desc)
  select b.pet_id, b.bought, (b.bought + interval '3 months')::date as ends,
         case when b.plan like 'Bath & Haircut%' then 'Elite Full Groom subscription' else 'Elite Bath subscription' end as pname,
         case when b.plan like 'Bath & Haircut%' then 2 else 0 end as cuts,
         count(*) filter (where s.item_name = 'Subscription Bath' and s.sale_date between b.bought and (b.bought + interval '3 months')::date)::int as baths_used,
         count(*) filter (where s.item_name = 'Subscription Haircut' and s.sale_date between b.bought and (b.bought + interval '3 months')::date)::int as cuts_used,
         max(s.sale_date) filter (where s.item_name like 'Subscription %' and s.sale_date between b.bought and (b.bought + interval '3 months')::date) as last_use
  from b left join s on s.pet_id = b.pet_id
  group by b.pet_id, b.bought, b.plan;
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'sub_expiring', 4,
         u.pname || ' ends on ' || to_char(u.ends, 'DD Mon') || ' with ' || greatest(6 - u.baths_used, 0) || ' free bath(s)' ||
         case when u.cuts - u.cuts_used > 0 then ' + ' || (u.cuts - u.cuts_used) || ' free haircut(s)' else '' end || ' unused - book now so they are not lost',
         u.ends, -(u.ends - d)
  from t_pet p join t_sub u using (pet_id)
  where d <= u.ends and u.ends - d <= 21 and (u.baths_used < 6 or u.cuts_used < u.cuts);
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'sub_due', 6,
         u.pname || ': ' || u.baths_used || ' of 6 free baths used' ||
         case when u.cuts > 0 then ', ' || u.cuts_used || ' of 2 haircuts used' else '' end ||
         ' - valid till ' || to_char(u.ends, 'DD Mon') || ', last visit ' || to_char(coalesce(u.last_use, u.bought), 'DD Mon') || ' - book the next one',
         coalesce(u.last_use, u.bought) + 14, d - coalesce(u.last_use, u.bought)
  from t_pet p join t_sub u using (pet_id)
  where d <= u.ends and u.ends - d > 21 and (u.baths_used < 6 or u.cuts_used < u.cuts)
    and d - coalesce(u.last_use, u.bought) >= 14 and p.last_visit <= coalesce(u.last_use, u.bought);
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name, 'sub_renew', 7,
         u.pname || ' finished' ||
         case when u.baths_used >= 6 and u.cuts_used >= u.cuts then ' - all free visits used'
              else ' on ' || to_char(u.ends, 'DD Mon') || ' (' || u.baths_used || ' of 6 baths used)' end ||
         ' - offer to renew (Rs ' || case when u.cuts > 0 then '2,500: 6 baths + 2 haircuts' else '1,500: 6 baths' end || ', 3 months)',
         least(u.ends, coalesce(u.last_use, u.ends)), coalesce(p.total_client_revenue, 0)
  from t_pet p join t_sub u using (pet_id)
  where (d > u.ends and d - u.ends <= 30)
     or (u.baths_used >= 6 and u.cuts_used >= u.cuts and d - u.last_use between 7 and 30);
  delete from t_cand c where c.type in ('bath_due', 'haircut_due')
     and exists (select 1 from t_cand x where x.type in ('sub_due', 'sub_expiring', 'sub_renew') and x.phone = c.phone and x.pet_id = c.pet_id);
  delete from t_cand a using t_cand b where a.type = 'vaccine_course' and b.type = 'vaccine_due' and a.phone = b.phone and lower(coalesce(a.pet, '')) = lower(coalesce(b.pet, ''));
  delete from t_cand a using t_cand b where a.type = 'vaccine_never' and b.type = 'sibling_vaccine' and a.phone = b.phone and a.pet_id = b.pet_id;
  delete from t_cand a using t_cand b
   where a.phone = b.phone and a.type = b.type and a.ctid > b.ctid
     and lower(coalesce(a.pet_id, a.pet, '')) in (lower(coalesce(b.pet_id, b.pet, '')), lower(coalesce(b.pet, '')));
  delete from t_cand where type in ('lead', 'report_ready', 'birthday');
  -- 4 Dec 2026: vaccination churned - no vaccination for more than a year (data since 2019);
  --   due this month (the month of the last vaccination) first
  insert into t_cand
  select p.phone, p.client_name, p.unit, p.pet_id, p.pet_name,
         case when extract(month from p.last_vaccination_visit) = extract(month from d) then 'vaccine_lapsed_due' else 'vaccine_lapsed' end,
         case when extract(month from p.last_vaccination_visit) = extract(month from d) then 7 else 11 end,
         'Vaccination lapsed - last vaccination on ' || to_char(p.last_vaccination_visit, 'DD Mon YYYY') || ' (' ||
         ((d - p.last_vaccination_visit) / 30) || ' months ago)' ||
         case when extract(month from p.last_vaccination_visit) = extract(month from d) then ' - the yearly vaccines are due this month' else '' end ||
         '. Ask to bring the pet for all due vaccines.',
         p.last_vaccination_visit + 365, -(d - p.last_vaccination_visit)
  from t_pet p
  where p.last_vaccination_visit is not null and p.last_vaccination_visit < d - 365
    and p.species ~* 'canine|feline|dog|cat';
  -- key customers: 2+ pets on the number, no visit (any pet) for 45 days to a year - check in, book for all pets
  insert into t_cand
  select g.phone, g.client, g.unit, null, g.names, 'multi_pet', 8,
         'Key customer - ' || g.n || ' pets (' || g.names || ') - last visit ' || to_char(g.last, 'DD Mon') || ' (' || (d - g.last) || ' days ago)' ||
         case when g.spend > 0 then ', spent Rs ' || to_char(round(g.spend), 'FM99,99,999') else '' end || ' - check in, book for all pets',
         g.last, g.spend
  from (select phone, (array_agg(client_name order by last_visit desc))[1] client, (array_agg(unit order by last_visit desc))[1] unit,
               count(*) n, left(string_agg(initcap(regexp_replace(pet_name, '\s*\(\d+\).*$', '')), ', ' order by last_visit desc), 80) names,
               max(last_visit) last, sum(coalesce(total_client_revenue, 0)) spend
          from t_pet group by phone having count(*) >= 2) g
  where g.last between d - 730 and d - 45;   -- 4 Dec 2026: 45 days to 2 years
  -- churned: the number has not been billed for more than a year (up to 2 years) - follow up, invite back
  insert into t_cand
  select c.phone, x.client, x.unit, null, x.pet, 'churned', 12,
         'Not visited for over 2 years - last visit ' || to_char(c.last, 'DD Mon YYYY') || coalesce(' (' || x.item || ')', '') ||
         ', ' || c.days || case when c.days = 1 then ' visit day' else ' visit days' end ||
         case when c.spend > 0 then ', spent Rs ' || to_char(round(c.spend), 'FM99,99,999') else '' end || ' - follow up, invite back',
         c.last, c.spend
  -- 4 Dec 2026: inactive for more than 2 years (whole history since 2019 is in sales). Fast form: totals per phone first,
  --   then the details of the last visit only for those phones (index on phone + date)
  from (select calldesk.norm_phone(client_phone) phone, max(sale_date) last, count(distinct sale_date)::int days, sum(amount) spend
          from vetbuddy.sales where client_id is not null and sale_date < d
         group by 1 having max(sale_date) < d - 730) c
  cross join lateral (select s.client_name client, s.sales_unit unit, s.patient_name pet, s.item_name item
                        from vetbuddy.sales s where calldesk.norm_phone(s.client_phone) = c.phone and s.sale_date = c.last limit 1) x
  where c.phone is not null;
  delete from t_cand where type in (select type from calldesk.reason_off);
  -- 4 Dec 2026: bath / haircut / multi-pet / churned / lapsed vaccination: not if contacted in the last 20 days
  --   (any call, or a list row that was called / reached / marked) - so at most once every 20 days
  delete from t_cand c where c.type in ('bath_due', 'haircut_due', 'multi_pet', 'churned', 'vaccine_lapsed', 'vaccine_lapsed_due')
     and (exists (select 1 from calldesk.calls k where k.phone = c.phone and k.call_at >= (d - 20)::timestamp)
       or exists (select 1 from calldesk.queue q where q.phone = c.phone and q.list_date between d - 20 and d - 1
                   and (q.connected_at is not null or q.outcome is not null or q.called_at is not null)));
  -- team lead switch: not called again within N days of an outgoing call (Corefactor / Runo)
  delete from t_cand c where calldesk.omitted(c.phone);   -- switched off by the team lead   -- not called (decided 16 Nov 2026)
  delete from t_cand c where c.phone is null or c.phone !~ '^[6-9]\d{9}$'
     or exists (select 1 from calldesk.exclusions x where x.phone = c.phone);
  delete from t_cand c where c.rank >= 7
     and exists (select 1 from calldesk.calls k where k.phone = c.phone and k.call_at >= (d - 3)::timestamp);
  delete from t_cand c where c.type not in ('vaccine_course', 'vaccine_due', 'bath_due', 'haircut_due', 'multi_pet', 'churned', 'vaccine_lapsed', 'vaccine_lapsed_due')
     and exists (
     select 1 from calldesk.queue q
      where q.phone = c.phone and q.list_date between d - 30 and d - 1
        and q.reasons @> jsonb_build_array(jsonb_build_object('type', c.type))
        and (q.connected_at is not null or q.outcome is not null or q.tries >= 3));
  -- 4 Dec 2026: vaccine reminders (5 days before / day / next day / 3rd day) stop once booked or closed
  delete from t_cand c where c.type in ('vaccine_course', 'vaccine_due') and exists (
     select 1 from calldesk.queue q where q.phone = c.phone and q.list_date between d - 10 and d - 1
        and q.reasons @> jsonb_build_array(jsonb_build_object('type', c.type))
        and q.outcome in ('booked', 'will_visit', 'not_interested', 'wrong_number', 'dnd', 'deceased'));
  -- the loop (17 Nov 2026): no number leaves. From the last list day:
  --   called (marked by the agent, answered in the logs, or closed): back the next day if it had 2+ dues, else in 7 days
  --   not reached after 3 tries: back in 7 days
  insert into calldesk.followups (phone, due, reasons, why, from_list)
  select q.phone,
         q.list_date + 7,   -- 4 Dec 2026: follow-ups always 7 days after the list (was 2 days for 2+ dues)
         (select coalesce(jsonb_agg(e), '[]') from jsonb_array_elements(q.reasons) e where e->>'type' not in ('callback', 'followup')),
         'called', q.list_date
  from calldesk.queue q
  where q.list_date = (select max(list_date) from calldesk.queue where list_date < d) and not q.superseded
    and (q.called_at is not null or q.connected_at is not null or (q.outcome is not null and q.outcome <> 'callback'))
    and coalesce(q.outcome, '') <> 'callback'
  on conflict (phone) do update set due = excluded.due, reasons = excluded.reasons, why = excluded.why, from_list = excluded.from_list, updated_at = now();
  insert into calldesk.followups (phone, due, reasons, why, from_list)
  select q.phone, d + 6,
         (select coalesce(jsonb_agg(e), '[]') from jsonb_array_elements(q.reasons) e where e->>'type' not in ('callback', 'followup')),
         'no answer', coalesce(q.carried_from, q.list_date)
  from calldesk.queue q
  where q.list_date = (select max(list_date) from calldesk.queue where list_date < d) and not q.superseded
    and q.called_at is null and q.connected_at is null and q.outcome is null
    and q.tries + (q.attempted_at is not null)::int >= 3
  on conflict (phone) do update set due = excluded.due, reasons = excluded.reasons, why = excluded.why, from_list = excluded.from_list, updated_at = now();
  create temp table t_carry on commit drop as
  select q.* from calldesk.queue q
  -- 26-11-2026: call-backs are carried on their date however far ahead they were set (up to 90 days), not only within 7 days
  where q.list_date between d - 90 and d - 1 and not q.superseded
    -- 4 Dec 2026: untouched rows are no longer carried to the next day (numbers repeated every day); only call-backs come back
    and ((false)
         or (q.outcome = 'callback' and (q.callback_at at time zone 'Asia/Kolkata')::date <= d))
    and not exists (select 1 from calldesk.exclusions x where x.phone = q.phone);
  delete from t_carry c where c.outcome is distinct from 'callback' and calldesk.omitted(c.phone);
  -- carried rows fill at most 60% of the team's capacity (most urgent first, call-backs always);
  -- the rest wait in the follow-up list with their priority and come back when there is room - nothing is lost
  insert into calldesk.followups (phone, due, reasons, why, from_list)
  select c.phone, d + 1,
         (select coalesce(jsonb_agg(e), '[]') from jsonb_array_elements(c.reasons) e where e->>'type' not in ('callback', 'followup', 'checkin')),
         'called', d - 1
  from (select distinct on (phone) * from t_carry order by phone, list_date desc) c
  where c.outcome is distinct from 'callback' and calldesk.called_on(c.phone, d - 1)
  on conflict (phone) do nothing;
  update calldesk.queue q set superseded = true
   where q.id in (select id from t_carry tc where tc.outcome is distinct from 'callback' and calldesk.called_on(tc.phone, d - 1));
  delete from t_carry tc where tc.outcome is distinct from 'callback' and calldesk.called_on(tc.phone, d - 1);
  create temp table t_carry_keep on commit drop as
  select z.id from (
    select c.id, c.outcome, row_number() over (order by (c.outcome = 'callback') desc, c.rank, c.score desc nulls last, c.id) rn
      from (select distinct on (phone) * from t_carry order by phone, list_date desc) c) z
  where z.outcome = 'callback'
     or z.rn <= (select floor(0.6 * coalesce(sum(daily_target), 0)) from calldesk.agents ax where ax.active and not calldesk.is_off(ax.id, d) and ax.role = 'agent' and daily_target > 0 and department in (select name from calldesk.departments where calls));
  insert into calldesk.followups (phone, due, reasons, why, from_list)
  select c.phone, d,
         (select coalesce(jsonb_agg(e), '[]') from jsonb_array_elements(c.reasons) e where e->>'type' not in ('callback', 'checkin')),
         'waiting', coalesce(c.carried_from, c.list_date)
  from (select distinct on (phone) * from t_carry order by phone, list_date desc) c
  where c.id not in (select id from t_carry_keep)
    and exists (select 1 from jsonb_array_elements(c.reasons) e where e->>'type' not in ('callback', 'checkin'))   -- check-ins are filler: not parked
  on conflict (phone) do nothing;
  update calldesk.queue q set superseded = true
   where q.id in (select id from t_carry) and q.phone not in (select tc.phone from t_carry tc where tc.id in (select id from t_carry_keep));
  delete from t_carry where phone not in (select tc.phone from t_carry tc where tc.id in (select id from t_carry_keep));
  insert into calldesk.queue (list_date, agent_id, phone, client, unit, rank, score, reasons, pets, tries, carried_from, outcome, callback_at)
  select d, c.agent_id, c.phone, c.client, c.unit,
         case when c.outcome = 'callback' then 0 else c.rank end, c.score,
         case when c.outcome = 'callback'
              then jsonb_build_array(jsonb_build_object('type', 'callback', 'rank', 0, 'set_on', to_char(coalesce((select (e->>'set_on')::date from jsonb_array_elements(c.reasons) e where e->>'type' = 'callback' and e ? 'set_on' limit 1), (c.updated_at at time zone 'Asia/Kolkata')::date), 'YYYY-MM-DD'),
                     'label', 'Call back – promised on ' || to_char(coalesce((select (e->>'set_on')::date from jsonb_array_elements(c.reasons) e where e->>'type' = 'callback' and e ? 'set_on' limit 1), (c.updated_at at time zone 'Asia/Kolkata')::date), 'DD Mon') || ' for ' || to_char(case when (c.callback_at at time zone 'Asia/Kolkata')::date < d then d + (c.callback_at at time zone 'Asia/Kolkata')::time else c.callback_at at time zone 'Asia/Kolkata' end, 'DD Mon, HH12:MI am')
                              || coalesce(' - ' || c.note, '')))
                   || (select coalesce(jsonb_agg(e), '[]'::jsonb) from jsonb_array_elements(c.reasons) e where e->>'type' <> 'callback')
              else c.reasons end,
         c.pets, c.tries + (c.attempted_at is not null)::int, coalesce(c.carried_from, c.list_date),
          case when c.outcome = 'callback' then 'callback' end, case when c.outcome = 'callback' then case when (c.callback_at at time zone 'Asia/Kolkata')::date < d then ((d + (c.callback_at at time zone 'Asia/Kolkata')::time) at time zone 'Asia/Kolkata') else c.callback_at end end   -- missed on an earlier day: same time today   -- 26-11-2026: keep the call-back time
  from (select distinct on (phone) * from t_carry order by phone, list_date desc) c
  on conflict (list_date, phone) do nothing;
  update calldesk.queue q set superseded = true from t_carry c where q.id = c.id;
  -- carried rows lose reasons that are no longer called; a row with nothing left is dropped
  update calldesk.queue q
     set reasons = x.r, rank = coalesce(x.mr, q.rank)
    from (select q2.id, coalesce(jsonb_agg(e) filter (where e->>'type' not in ('lead', 'report_ready', 'birthday', 'appt_tomorrow', 'missed_call')), '[]'::jsonb) r,
                 min((e->>'rank')::int) filter (where e->>'type' not in ('lead', 'report_ready', 'birthday', 'appt_tomorrow', 'missed_call')) mr
            from calldesk.queue q2, jsonb_array_elements(q2.reasons) e
           where q2.list_date = d and q2.reasons::text ~ '"(lead|report_ready|birthday|appt_tomorrow|missed_call)"'   -- also date-bound reasons
           group by q2.id) x
   where q.id = x.id;
  delete from calldesk.queue q where q.list_date = d and q.reasons = '[]'::jsonb and q.dialed_at is null and q.outcome is null and q.note is null;
  perform calldesk.deceased_clean(d);   -- carried rows and follow-ups: nothing about a deceased pet (23 Nov 2026)
  delete from t_cand c where exists (select 1 from calldesk.queue q where q.list_date = d and q.phone = c.phone);
  -- follow-ups that are due (the loop): one "Follow-up" reason with what was due last time
  insert into t_cand
  select f.phone, lq.client, lq.unit, null, null, 'followup',
         case when f.why = 'waiting' then coalesce((select min((e->>'rank')::int) from jsonb_array_elements(f.reasons) e), 9) when f.why = 'called' and jsonb_array_length(f.reasons) >= 2 then 5 else 9 end,
         'Follow-up - ' || case when f.why = 'called' then 'called on ' when f.why = 'waiting' then 'waiting since ' else 'no answer 3 times since ' end || to_char(f.from_list, 'DD Mon') ||
         coalesce(': ' || left((select string_agg(x.l, ' | ' order by x.r) from (select regexp_replace(regexp_replace(e->>'label', '\s+-\s+.*$', ''), '\s*\(.*$', '') l, min((e->>'rank')::int) r from jsonb_array_elements(f.reasons) e group by 1) x), 160), ''),
         f.due, 0
  from calldesk.followups f
  left join lateral (select q.client, q.unit from calldesk.queue q where q.phone = f.phone order by q.list_date desc limit 1) lq on true
  where f.due <= d
    and not exists (select 1 from calldesk.queue q where q.list_date = d and q.phone = f.phone)
    and not exists (select 1 from calldesk.exclusions x where x.phone = f.phone)
    and not exists (select 1 from calldesk.reason_off o where o.type = 'followup');
  insert into calldesk.followups (phone, due, reasons, why, from_list)
  select c.phone, d + 1, coalesce(jsonb_agg(jsonb_build_object('type', c.type, 'rank', c.rank, 'label', c.label)) filter (where c.type not in ('followup', 'checkin')), '[]'), 'called', d - 1
    from t_cand c where calldesk.called_on(c.phone, d - 1) group by c.phone
  on conflict (phone) do nothing;
  delete from t_cand c where calldesk.called_on(c.phone, d - 1);
  -- 6 Dec 2026: a CALLED number rests 7 days - called on 1 Dec, back from 8 Dec at the earliest.
  --   Called = an outgoing call in the logs (Corefactor / Runo) or a list row marked called / reached / closed.
  --   A number that was on a list but NOT called can come again (was: every number on a list rested 7 days).
  --   Exceptions (time-critical, few): the customer's missed call, tomorrow's appointment, report ready, after surgery, vaccine days.
  delete from t_cand c where c.type not in ('missed_call', 'appt_tomorrow', 'report_ready', 'post_surgery', 'vaccine_course', 'vaccine_due')
     and (exists (select 1 from calldesk.calls k where k.phone = c.phone and k.direction = 'out'
                   and k.call_at >= (d - 6)::timestamp and k.call_at < d::timestamp)
       or exists (select 1 from calldesk.queue q where q.phone = c.phone and q.list_date between d - 6 and d - 1
                   and (q.called_at is not null or q.connected_at is not null or q.outcome is not null)));
  -- a waiting follow-up whose number also has a fresh due today: the fresh reason wins (the follow-up leaves when the number is placed)
  delete from t_cand c where c.type = 'followup' and exists (select 1 from t_cand c2 where c2.phone = c.phone and c2.type <> 'followup');
  -- nothing about a deceased pet, and no call to a number whose pets are all deceased (23 Nov 2026)
  delete from t_cand c where exists (select 1 from calldesk.deceased_pets x where x.pet_id = c.pet_id)
     or (c.phone in (select phone from calldesk.deceased_map) and calldesk.deceased_hit(c.phone, jsonb_strip_nulls(jsonb_build_object('pet', c.pet))));
  create temp table t_row on commit drop as
  select c.phone,
         (array_agg(c.type order by c.rank, c.score desc))[1] as top_type,
         (array_agg(c.client order by c.rank) filter (where c.client is not null))[1] as client,
         (array_agg(c.unit order by c.rank) filter (where c.unit is not null))[1] as unit,
         min(c.rank) as rank,
         max(c.score) filter (where c.rank = c.top) as score,
         jsonb_agg(distinct jsonb_strip_nulls(jsonb_build_object('type', c.type, 'rank', c.rank, 'label', c.label,
                                                                 'pet', c.pet, 'due', c.due))) as reasons
  from (select t_cand.*, min(rank) over (partition by phone) as top from t_cand) c
  group by c.phone;
  create temp table t_rowpets on commit drop as
  select tr.phone, coalesce(jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
           'pet_id', p.pet_id, 'name', p.pet_name, 'species', p.species, 'breed', p.breed, 'unit', p.unit,
           'last_visit', p.last_visit, 'first_visit', p.first_visit_date, 'visits', p.client_visit_count,
           'revenue', round(p.total_client_revenue), 'last_service', p.last_service_name,
           'last_vaccination', p.last_vaccination_visit, 'last_bath', p.last_bathing_visit,
           'last_haircut', p.last_haircut_visit, 'last_consultation', p.last_consultation_visit))
           order by p.last_visit desc) filter (where p.pet_id is not null), '[]') as pets
  from t_row tr
  left join lateral (select * from t_pet where t_pet.phone = tr.phone order by last_visit desc limit 6) p on true
  group by tr.phone;
  create temp table t_agent on commit drop as
  select ag.id, ag.units, ag.daily_target as target,
         (select count(*) from calldesk.queue q where q.list_date = d and q.agent_id = ag.id)::int as n
  from calldesk.agents ag where ag.active and not calldesk.is_off(ag.id, d) and ag.role = 'agent' and ag.daily_target > 0 and ag.department in (select name from calldesk.departments where calls);
  select coalesce(sum(target), 0) into capacity from t_agent;
  -- 4 Dec 2026: at least 90% of the day's calls are fresh numbers - follow-ups (and call-backs) fill at most 10%;
  --   the follow-ups that do not fit stay in the follow-up list for a later day (nothing is lost)
  delete from t_row where phone in (
    select z.phone from (select t.phone, row_number() over (order by t.rank, t.score desc nulls last, t.phone) rn
                           from t_row t where t.top_type = 'followup') z
     where z.rn > greatest(0, floor(0.10 * capacity) - (select count(*) from calldesk.queue q where q.list_date = d and q.outcome = 'callback')));
  for r in select t.*, rp.pets from t_row t join t_rowpets rp using (phone)
           order by (t.rank = 12), row_number() over (partition by t.top_type order by t.score desc nulls last, t.phone)::numeric
                    / case t.top_type when 'missed_call' then 40 when 'appt_tomorrow' then 35 when 'appt_missed' then 20
                                      when 'post_surgery' then 15 when 'vaccine_due' then 40 when 'review_due' then 20
                                      when 'report_ready' then 5 when 'reminder' then 5 when 'grooming_due' then 10
                                      when 'bath_due' then 12 when 'haircut_due' then 8 when 'consult_followup' then 15
                                      when 'new_pet' then 10 when 'rabies_course' then 10 when 'vaccine_course' then 30 when 'deworm_due' then 10 when 'tick_recheck' then 8 when 'sibling_vaccine' then 10 when 'birthday' then 10 when 'senior_check' then 10 when 'vaccine_never' then 10 when 'boarding_holiday' then 15 when 'sub_due' then 15 when 'sub_expiring' then 15 when 'sub_renew' then 10 when 'multi_pet' then 15 when 'followup' then 30 when 'churned' then 10 when 'lead' then 10 when 'appt_reminder' then 15 when 'appt_after' then 10 when 'vaccine_lapsed_due' then 25 when 'vaccine_lapsed' then 15 else 1 end,
                    t.rank, t.phone loop
    a := null;
    if capacity > 0 then
      select id into a from t_agent where n < target and (units = '{}' or r.unit = any (units))
       order by (units = '{}'), n::numeric / target, id limit 1;
      if a is null then
        if r.rank < 12 then dropped := dropped + 1; end if;
        -- not fitted today (capacity / units): waits as a follow-up with its priority - not lost
        if r.rank <= 6 then   -- 4 Dec 2026: only urgent dues wait; segments (bath, haircut, churned...) are found again daily
          insert into calldesk.followups (phone, due, reasons, why, from_list)
          values (r.phone, d + 1, (select coalesce(jsonb_agg(e), '[]') from jsonb_array_elements(r.reasons) e where e->>'type' not in ('callback', 'followup', 'checkin')), 'waiting', d)
          on conflict (phone) do nothing;
        end if;
        -- 6 Dec 2026: kept on today's list unassigned - balance_lists gives it to an agent of ANOTHER unit who is short
        --   of 200 (own-unit numbers always come first). Rows still unassigned after balancing are removed below.
        if r.rank < 12 then
          insert into calldesk.queue (list_date, agent_id, phone, client, unit, rank, score, reasons, pets)
          values (d, null, r.phone, r.client, r.unit, r.rank, coalesce(r.score, 0), r.reasons, r.pets)
          on conflict (list_date, phone) do nothing;
        end if;
        continue;
      end if;
      update t_agent set n = n + 1 where id = a;
    elsif r.rank = 12 then
      continue;
    end if;
    insert into calldesk.queue (list_date, agent_id, phone, client, unit, rank, score, reasons, pets)
    values (d, a, r.phone, r.client, r.unit, r.rank, coalesce(r.score, 0), r.reasons, r.pets)
    on conflict (list_date, phone) do nothing;
  end loop;
  -- follow-ups now on a list leave the waiting list (the ones that did not fit wait for the next day)
  delete from calldesk.followups f where f.due <= d
     and exists (select 1 from calldesk.queue q where q.list_date = d and q.phone = f.phone and q.agent_id is not null);
  for r in select q.id, q.unit from calldesk.queue q
           where q.list_date = d and (q.agent_id is null or q.agent_id not in (select id from t_agent)
                  or not exists (select 1 from t_agent ta where ta.id = q.agent_id and (ta.units = '{}' or q.unit = any (ta.units)))) loop
    -- 6 Dec 2026: only an own-unit agent WITH ROOM; otherwise left unassigned for balance_lists (other units, step 2d)
    select id into a from t_agent where n < target and (units = '{}' or r.unit = any (units)) order by n::numeric / target, id limit 1;
    if a is null then update calldesk.queue set agent_id = null where id = r.id; continue; end if;
    update calldesk.queue set agent_id = a where id = r.id;
    update t_agent set n = n + 1 where id = a;
  end loop;
  perform calldesk.balance_lists(d);   -- every agent exactly their target (200) of VISIBLE calls, within their units
  perform calldesk.balance_lists(d);   -- second pass: trims anyone left over target, tops up anyone short
  -- 6 Dec 2026: numbers placed by balancing leave the waiting list; numbers nobody had room for are taken off today's list
  delete from calldesk.followups f where f.due <= d + 1
     and exists (select 1 from calldesk.queue q where q.list_date = d and q.phone = f.phone and q.agent_id is not null);
  delete from calldesk.queue where list_date = d and agent_id is null
     and dialed_at is null and called_at is null and attempted_at is null and skipped_at is null and outcome is null and note is null;
  -- (16 Nov 2026) no copy of the bills any more: cd_bills reads vetbuddy.sales directly
  update calldesk.queue q set try_slot = h.slot, try_note = h.note
  from (select x.phone,
               coalesce(x.ans_slot, case when not x.f_m then 'morning' when not x.f_e then 'evening' when not x.f_a then 'afternoon' else 'evening' end) as slot,
               case when x.ans_slot is not null then 'Answered before in the ' || x.ans_slot
                    else 'Not answered ' || x.fails || case when x.fails = 1 then ' time' else ' times' end || ' (' || x.failed || ') - try the ' ||
                         case when not x.f_m then 'morning' when not x.f_e then 'evening' when not x.f_a then 'afternoon' else 'evening' end end as note
        from (select k.phone,
                     mode() within group (order by k.slot) filter (where k.answered) as ans_slot,
                     count(*) filter (where not k.answered and k.direction <> 'in') as fails,
                     string_agg(distinct k.slot, ', ') filter (where not k.answered and k.direction <> 'in') as failed,
                     coalesce(bool_or(k.slot = 'morning') filter (where not k.answered and k.direction <> 'in'), false) as f_m,
                     coalesce(bool_or(k.slot = 'afternoon') filter (where not k.answered and k.direction <> 'in'), false) as f_a,
                     coalesce(bool_or(k.slot = 'evening') filter (where not k.answered and k.direction <> 'in'), false) as f_e
              from (select phone, answered, coalesce(direction, '?') as direction,
                           case when extract(hour from call_at) < 12 then 'morning' when extract(hour from call_at) < 16 then 'afternoon' else 'evening' end as slot
                      from calldesk.calls where call_at >= (d - 30)::timestamp) k
              group by k.phone) x
        where x.ans_slot is not null or x.fails > 0) h
  where q.list_date = d and q.phone = h.phone;
  select jsonb_build_object('day', d, 'agents', (select count(*) from t_agent), 'capacity', capacity,
           'rows', count(*), 'carried', count(*) filter (where carried_from is not null),
           'must_call_not_fitted', dropped,
           'by_reason', (select jsonb_object_agg(t, n) from (
               select e->>'type' t, count(*) n from calldesk.queue q2, jsonb_array_elements(q2.reasons) e
                where q2.list_date = d group by 1) z))
    into stats from calldesk.queue where list_date = d;
  return stats;
end $function$;

CREATE OR REPLACE FUNCTION calldesk.balance_lists(d date)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'calldesk', 'public'
AS $function$
declare ag record; r record; a int; moved int := 0; waited int := 0; filled int := 0; extra int; need int; pp jsonb;
begin
  create temp table if not exists t_bal (id int primary key, units text[], target int, n int) on commit drop;
  truncate t_bal;
  -- only rows the agent can see count towards the target
  create temp table if not exists t_vis (id bigint primary key) on commit drop;
  truncate t_vis;
  insert into t_vis select distinct v.id from calldesk.visible_ids(d, d) v;
  insert into t_bal select g.id, g.units, g.daily_target,
         (select count(*) from calldesk.queue q where q.list_date = d and q.agent_id = g.id and q.id in (select id from t_vis))::int
    from calldesk.agents g where g.active and not calldesk.is_off(g.id, d) and g.role = 'agent' and g.daily_target > 0 and g.department in (select name from calldesk.departments where calls);

  -- 1. over target: least urgent untouched rows move to an allowed agent with room, else wait as follow-ups
  for ag in select * from t_bal where n > target loop
    extra := ag.n - ag.target;
    for r in select q.id, q.phone, q.unit, q.reasons, q.carried_from, q.list_date from calldesk.queue q
              where q.list_date = d and q.agent_id = ag.id and q.called_at is null and q.dialed_at is null
                and q.attempted_at is null and q.skipped_at is null and coalesce(q.outcome, '') <> 'callback' and q.id in (select id from t_vis)
              order by q.rank desc, q.score asc nulls first, q.id desc limit extra loop
      select id into a from t_bal where n < target and id <> ag.id and (units = '{}' or r.unit = any (units))
       order by (units = '{}'), n::numeric / target, id limit 1;
      if a is not null then
        update calldesk.queue set agent_id = a where id = r.id;
        update t_bal set n = n + 1 where id = a;
        moved := moved + 1;
      elsif exists (select 1 from jsonb_array_elements(r.reasons) e where e->>'type' not in ('callback', 'followup', 'checkin')) then
        insert into calldesk.followups (phone, due, reasons, why, from_list)
        values (r.phone, d + 1, (select coalesce(jsonb_agg(e), '[]') from jsonb_array_elements(r.reasons) e where e->>'type' not in ('callback', 'followup', 'checkin')),
                'waiting', coalesce(r.carried_from, r.list_date))
        on conflict (phone) do nothing;
        delete from calldesk.queue where id = r.id;
        waited := waited + 1;
      else
        delete from calldesk.queue where id = r.id;   -- a check-in only (filler): dropped, not parked
      end if;
      update t_bal set n = n - 1 where id = ag.id;
    end loop;
  end loop;

  -- 2. under target: unassigned rows of their units first
  for r in select q.id, q.unit from calldesk.queue q where q.list_date = d and q.agent_id is null and q.id in (select id from t_vis) order by q.rank, q.score desc loop
    select id into a from t_bal where n < target and (units = '{}' or r.unit = any (units)) order by (units = '{}'), n::numeric / target, id limit 1;
    continue when a is null;
    update calldesk.queue set agent_id = a where id = r.id;
    update t_bal set n = n + 1 where id = a;
  end loop;

  -- 2b. still under target: follow-ups waiting for room (same unit rules, not called yesterday), most urgent first
  for ag in select * from t_bal where n < target order by (units = '{}') loop
    need := ag.target - ag.n;
    for r in select f.phone, f.reasons, f.why, f.from_list, lq.client, lq.unit, lq.pets,
                    coalesce((select min((e->>'rank')::int) from jsonb_array_elements(f.reasons) e), 9) rk
               from calldesk.followups f
               join lateral (select q.client, q.unit, q.pets from calldesk.queue q where q.phone = f.phone order by q.list_date desc limit 1) lq on true
              where f.due <= d and (ag.units = '{}' or lq.unit = any (ag.units))
                and not exists (select 1 from calldesk.queue q where q.list_date = d and q.phone = f.phone)
                and not exists (select 1 from calldesk.exclusions x where x.phone = f.phone)
                and not exists (select 1 from calldesk.reason_off o where o.type = 'followup')
                and not calldesk.omitted(f.phone) and not calldesk.called_on(f.phone, d - 1)
              order by 8, f.due limit need loop
      insert into calldesk.queue (list_date, agent_id, phone, client, unit, rank, score, reasons, pets)
      values (d, ag.id, r.phone, r.client, r.unit, r.rk, 0,
              jsonb_build_array(jsonb_build_object('type', 'followup', 'rank', r.rk,
                'label', 'Follow-up - ' || case when r.why = 'called' then 'called on ' when r.why = 'waiting' then 'waiting since ' else 'no answer 3 times since ' end
                         || to_char(r.from_list, 'DD Mon') ||
                         coalesce(': ' || left((select string_agg(x.l, ' | ' order by x.r) from (select regexp_replace(regexp_replace(e->>'label', '\s+-\s+.*$', ''), '\s*\(.*$', '') l, min((e->>'rank')::int) r from jsonb_array_elements(r.reasons) e group by 1) x), 160), ''))),
              coalesce(r.pets, '[]'))
      on conflict (list_date, phone) do nothing;
      delete from calldesk.followups where phone = r.phone;
      update t_bal set n = n + 1 where id = ag.id;
      filled := filled + 1;
    end loop;
  end loop;

  -- 2c. (24 Nov 2026) Vet on Wheels agents still under target: unassigned customers of their parent clinic
  --     (calldesk.vow_parent) with a reason that can be done at home (calldesk.home_visit_reasons), most urgent first.
  --     Clinic agents get their unit's rows first (step 2), so this only takes what is left.
  for ag in select * from t_bal where n < target and exists (select 1 from calldesk.vow_parent v where v.vow_unit = any (units)) order by n::numeric / target, id loop
    need := ag.target - ag.n;
    with pick as (
      select q.id from calldesk.queue q
       where q.list_date = d and q.agent_id is null and q.id in (select id from t_vis)
         and calldesk.home_ok(ag.units, q.unit, q.reasons)
       order by q.rank, q.score desc nulls last, q.id limit need),
    upd as (update calldesk.queue q set agent_id = ag.id from pick where q.id = pick.id returning 1)
    select count(*) into extra from upd;
    update t_bal set n = n + extra where id = ag.id;
  end loop;

  -- 2d. (6 Dec 2026) 200 is mandatory: agents still short take today's unassigned numbers of OTHER units
  --     (what the own-unit agents had no room for), most urgent first, the shortest agent first.
  for r in select q.id from calldesk.queue q where q.list_date = d and q.agent_id is null and q.id in (select id from t_vis)
            order by q.rank, q.score desc nulls last, q.id loop
    select id into a from t_bal where n < target order by n::numeric / target, id limit 1;
    exit when a is null;
    update calldesk.queue set agent_id = a where id = r.id;
    update t_bal set n = n + 1 where id = a;
    moved := moved + 1;
  end loop;

  -- 3. still under target: "Check-in" calls - active customers of their units, not on a list for 14 days, no call for 7 days
  if exists (select 1 from t_bal where n < target) and not exists (select 1 from calldesk.reason_off o where o.type = 'checkin') then
    create temp table if not exists t_chk (phone text primary key, client text, unit text, last date, spend numeric, used boolean default false) on commit drop;
    truncate t_chk;
    insert into t_chk (phone, client, unit, last, spend)
    select z.phone, z.client, z.unit, z.last, z.spend from (
      select calldesk.norm_phone(s.client_phone) phone, (array_agg(s.client_name order by s.sale_date desc))[1] client,
             (array_agg(s.sales_unit order by s.sale_date desc))[1] unit, max(s.sale_date) last, sum(s.amount) spend
        from vetbuddy.sales s where s.client_id is not null and s.sale_date >= d - 365 and s.sale_date < d
       group by 1) z
    where z.phone ~ '^[6-9]\d{9}$' and z.last between d - 365 and d - 21
      and not exists (select 1 from calldesk.exclusions x where x.phone = z.phone)
      and not exists (select 1 from calldesk.queue q where q.phone = z.phone and q.list_date between d - 14 and d)
      and not exists (select 1 from calldesk.followups f where f.phone = z.phone)
      and not exists (select 1 from calldesk.calls k where k.phone = z.phone and k.call_at >= (d - 7)::timestamp)
      and not calldesk.omitted(z.phone);
    -- (24 Nov 2026) clinic agents first; a Vet on Wheels agent also gets check-ins of its parent clinic (offer a home visit)
    for ag in select * from t_bal where n < target order by (units = '{}'), exists (select 1 from calldesk.vow_parent v where v.vow_unit = any (units)) loop
      need := ag.target - ag.n;
      for r in select c.* from t_chk c where not c.used and (ag.units = '{}' or c.unit = any (ag.units)
                       or c.unit in (select v.clinic_unit from calldesk.vow_parent v where v.vow_unit = any (ag.units)))
                order by (ag.units = '{}' or c.unit = any (ag.units)) desc, c.spend desc nulls last limit need loop
        select coalesce(jsonb_agg(p), '[]') into pp from (
          select jsonb_strip_nulls(jsonb_build_object('pet_id', x.pid, 'name', x.patient_name, 'species', x.species, 'breed', x.breed, 'last_visit', x.sale_date)) p
            from (select distinct on (substring(s2.client_id from '\(([^)]*)\)')) substring(s2.client_id from '\(([^)]*)\)') pid,
                         s2.patient_name, s2.species, s2.breed, s2.sale_date
                    from vetbuddy.sales s2 where calldesk.norm_phone(s2.client_phone) = r.phone and s2.sale_date >= d - 365
                   order by substring(s2.client_id from '\(([^)]*)\)'), s2.sale_date desc) x
           order by x.sale_date desc limit 6) y;
        insert into calldesk.queue (list_date, agent_id, phone, client, unit, rank, score, reasons, pets)
        values (d, ag.id, r.phone, r.client, r.unit, 12, coalesce(r.spend, 0),
                jsonb_build_array(jsonb_build_object('type', 'checkin', 'rank', 12,
                  'label', case when ag.units = '{}' or r.unit = any (ag.units)
                    then 'Check-in - last visit ' || to_char(r.last, 'DD Mon') || ' (' || (d - r.last) || ' days ago) - ask how the pet is, book the next visit'
                    else 'Check-in (Vet on Wheels) - last clinic visit ' || to_char(r.last, 'DD Mon') || ' (' || (d - r.last) || ' days ago) - ask how the pet is, offer a home visit' end)),
                pp)
        on conflict (list_date, phone) do nothing;
        update t_chk set used = true where phone = r.phone;
        update t_bal set n = n + 1 where id = ag.id;
        filled := filled + 1;
      end loop;
    end loop;
    -- 3a. (26-11-2026) clinic agents still short (new / small clinic, many reasons switched off): older VetBuddy customers
    --     of their own units - last visit 7+ days ago, not on a list and not called in the last 3 days, highest spend first
    for ag in select * from t_bal where n < target and units <> '{}' order by n::numeric / target, id loop
      need := ag.target - ag.n;
      for r in select z.phone, z.client, z.unit, z.last, z.spend from (
                 select calldesk.norm_phone(s.client_phone) phone, (array_agg(s.client_name order by s.sale_date desc))[1] client,
                        (array_agg(s.sales_unit order by s.sale_date desc))[1] unit, max(s.sale_date) last, sum(s.amount) spend
                   from vetbuddy.sales s where s.client_id is not null and s.sales_unit = any (ag.units) and s.sale_date < d group by 1) z
               where z.phone ~ '^[6-9]\d{9}$' and z.last <= d - 7
                 and not exists (select 1 from calldesk.queue q where q.phone = z.phone and q.list_date between d - 3 and d)
                 and not exists (select 1 from calldesk.queue q where q.phone = z.phone and q.called_at >= (d - 3)::timestamp)
                 and not exists (select 1 from calldesk.calls k where k.phone = z.phone and k.call_at >= (d - 3)::timestamp)
                 and not exists (select 1 from calldesk.exclusions x where x.phone = z.phone)
                 and not exists (select 1 from calldesk.followups f where f.phone = z.phone)
                 and not calldesk.omitted(z.phone)
               order by z.spend desc nulls last limit need loop
        select coalesce(jsonb_agg(p), '[]') into pp from (
          select jsonb_strip_nulls(jsonb_build_object('pet_id', x.pid, 'name', x.patient_name, 'species', x.species, 'breed', x.breed, 'last_visit', x.sale_date)) p
            from (select distinct on (substring(s2.client_id from '\(([^)]*)\)')) substring(s2.client_id from '\(([^)]*)\)') pid,
                         s2.patient_name, s2.species, s2.breed, s2.sale_date
                    from vetbuddy.sales s2 where calldesk.norm_phone(s2.client_phone) = r.phone and s2.sale_date >= d - 365
                   order by substring(s2.client_id from '\(([^)]*)\)'), s2.sale_date desc) x
           order by x.sale_date desc limit 6) y;
        insert into calldesk.queue (list_date, agent_id, phone, client, unit, rank, score, reasons, pets)
        values (d, ag.id, r.phone, r.client, r.unit, 12, coalesce(r.spend, 0),
                jsonb_build_array(jsonb_build_object('type', 'checkin', 'rank', 12,
                  'label', 'Check-in - last visit ' || to_char(r.last, 'DD Mon') || ' (' || (d - r.last) || ' days ago) - ask how the pet is, book the next visit')),
                pp)
        on conflict (list_date, phone) do nothing;
        update t_bal set n = n + 1 where id = ag.id;
        filled := filled + 1;
      end loop;
    end loop;
    -- 3b. still short ("Any" agents): older customers from before VetBuddy (Dec 2025), not seen since, unit unknown
    if exists (select 1 from t_bal where n < target and units = '{}') then
      create temp table if not exists t_new (phone text primary key) on commit drop;
      truncate t_new;
      insert into t_new select distinct calldesk.norm_phone(s.client_phone) from vetbuddy.sales s where s.client_phone is not null on conflict do nothing;
      for ag in select * from t_bal where n < target and units = '{}' order by id loop
        need := ag.target - ag.n;
        for r in select o.phone, o.client_name, o.last_date, o.last_pet, o.spend from vetbuddy.sales_old_summary o
                  where o.phone ~ '^[6-9]\d{9}$'
                    and not exists (select 1 from t_new n2 where n2.phone = o.phone)
                    and not exists (select 1 from calldesk.exclusions x where x.phone = o.phone)
                    and not exists (select 1 from calldesk.queue q where q.phone = o.phone and q.list_date between d - 30 and d)
                    and not exists (select 1 from calldesk.followups f where f.phone = o.phone)
                    and not exists (select 1 from calldesk.calls k where k.phone = o.phone and k.call_at >= (d - 30)::timestamp)
                    and not calldesk.omitted(o.phone)
                  order by o.last_date desc, o.spend desc nulls last limit need loop
          insert into calldesk.queue (list_date, agent_id, phone, client, unit, rank, score, reasons, pets)
          values (d, ag.id, r.phone, initcap(r.client_name), null, 13, coalesce(r.spend, 0),
                  jsonb_build_array(jsonb_build_object('type', 'checkin', 'rank', 13,
                    'label', 'Check-in (old customer) - last visit ' || to_char(r.last_date, 'DD Mon YYYY') || coalesce(' with ' || initcap(r.last_pet), '') || ' - invite them back')),
                  case when r.last_pet is not null then jsonb_build_array(jsonb_build_object('name', initcap(r.last_pet), 'last_visit', r.last_date)) else '[]'::jsonb end)
          on conflict (list_date, phone) do nothing;
          if found then update t_bal set n = n + 1 where id = ag.id; filled := filled + 1; end if;
        end loop;
      end loop;
    end if;
  end if;
  return jsonb_build_object('moved', moved, 'waiting', waited, 'checkin_added', filled,
                            'short', (select coalesce(jsonb_object_agg(g.name, b.target - b.n), '{}') from t_bal b join calldesk.agents g on g.id = b.id where b.n < b.target));
end $function$
;

CREATE OR REPLACE FUNCTION calldesk.rebalance_today(p_day date DEFAULT NULL::date, p_full boolean DEFAULT false)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'calldesk', 'public'
AS $function$
declare
  d date := coalesce(p_day, calldesk.today());
  released int := 0; placed int := 0; pulled int := 0; k int;
  ag record; r record; a int; need int; bal jsonb;
begin
  if not exists (select 1 from calldesk.queue where list_date = d) then
    return jsonb_build_object('day', d, 'skipped', 'no list for this day yet');
  end if;
  create temp table if not exists t_rb (id int primary key, units text[], target int, n int) on commit drop;
  truncate t_rb;
  -- only active agents (role agent, target above 0) get numbers - never team leads
  insert into t_rb select g.id, g.units, g.daily_target,
         (select count(*) from calldesk.queue q where q.list_date = d and q.agent_id = g.id)::int
    from calldesk.agents g where g.active and not calldesk.is_off(g.id, d) and g.role = 'agent' and g.daily_target > 0 and g.department in (select name from calldesk.departments where calls);

  -- 1. untouched rows held by a team lead, an inactive agent, or an agent whose units do not include the row's unit: released
  with x as (
    update calldesk.queue q set agent_id = null
     where q.list_date = d and q.agent_id is not null
       and q.called_at is null and q.dialed_at is null and q.attempted_at is null and q.skipped_at is null
       and q.outcome is null and q.note is null
       and not exists (select 1 from t_rb b where b.id = q.agent_id)   -- 6 Dec 2026: cross-unit rows (200 rule) stay with their agent
    returning 1)
  select count(*) into released from x;
  update t_rb b set n = (select count(*) from calldesk.queue q where q.list_date = d and q.agent_id = b.id);

  -- 2. unassigned rows go to an allowed agent with room (agents with units first)
  for r in select q.id, q.unit from calldesk.queue q where q.list_date = d and q.agent_id is null order by q.rank, q.score desc nulls last, q.id loop
    a := null;
    select id into a from t_rb where n < target and (units = '{}' or r.unit = any (units))
     order by (units = '{}'), n::numeric / target, id limit 1;
    if a is null then   -- 6 Dec 2026: no own-unit room - any agent still short of target
      select id into a from t_rb where n < target order by n::numeric / target, id limit 1;
    end if;
    continue when a is null;
    update calldesk.queue set agent_id = a where id = r.id;
    update t_rb set n = n + 1 where id = a;
    placed := placed + 1;
  end loop;

  -- 3. agents with units still under target (e.g. added today): take untouched rows of their units from "Any" agents, most urgent first
  for ag in select * from t_rb where units <> '{}' and n < target order by n::numeric / target, id loop
    need := ag.target - ag.n;
    with pick as (
      select q.id from calldesk.queue q join t_rb h on h.id = q.agent_id and h.units = '{}'
       where q.list_date = d and q.unit = any (ag.units)
         and q.called_at is null and q.dialed_at is null and q.attempted_at is null and q.skipped_at is null
         and q.outcome is null and q.note is null
       order by q.rank, q.score desc nulls last, q.id limit need),
    upd as (update calldesk.queue q set agent_id = ag.id from pick where q.id = pick.id returning 1)
    select count(*) into k from upd;
    pulled := pulled + k;
  end loop;
  update t_rb b set n = (select count(*) from calldesk.queue q where q.list_date = d and q.agent_id = b.id);

  -- 4. full run: top everyone up to target (follow-ups, check-ins) and trim anyone over target
  if p_full then bal := calldesk.balance_lists(d); end if;
  return jsonb_build_object('day', d, 'released', released, 'placed', placed, 'pulled_from_any', pulled, 'balance', bal,
           'short', (select coalesce(jsonb_object_agg(g.name, b.target - b.n), '{}') from t_rb b join calldesk.agents g on g.id = b.id where b.n < b.target));
end $function$
;

commit;
