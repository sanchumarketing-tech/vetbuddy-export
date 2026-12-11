-- =====================================================================
-- 67  Bangalore numbers out of the Call Desk (11 Dec 2026)
--   Bangalore customer = a number billed (or booked / a lead) ONLY at a Bangalore clinic
--   (Koramangala, Koramangala 2/3, Whitefield, or any unit text with Bangalore / Bengaluru),
--   and never billed or booked at any other Sanchu clinic. A number that also visited Chennai /
--   Coimbatore / Madurai stays.
--   These numbers go on the exclusion list (reason 'other', note 'Bangalore customer'), the same list
--   DND / deceased use - so the daily build, top-ups, follow-ups and call-backs all leave them out.
--   Today's untouched rows and the follow-up list are cleaned now. Rows an agent already worked stay.
--   Nothing is deleted from sales / leads / appointments.  Undo: see the end.
--   Run in pgAdmin (F5). Step 1 only counts; step 2 applies.
-- =====================================================================

-- ---------- STEP 1: preview (changes nothing) ----------
with blr as (select '(koramangala|whitefield|bangalore|bengaluru|indiranagar|hsr layout|jayanagar|hebbal|electronic city|marathahalli|yelahanka|banashankari)' re),
hits as (   -- every unit a number was seen at
  select calldesk.norm_phone(client_phone) phone, sales_unit unit from vetbuddy.sales where client_phone is not null
  union all select phone, last_unit from vetbuddy.sales_old_summary
  union all select calldesk.norm_phone(phone), clinic from calldesk.appointments
  union all select calldesk.norm_phone(phone), unit from calldesk.leads
),
p as (
  select h.phone,
         bool_or(coalesce(h.unit, '') ~* (select re from blr)) any_blr,
         bool_or(coalesce(h.unit, '') <> '' and coalesce(h.unit, '') !~* (select re from blr)) any_other
    from hits h where h.phone ~ '^[6-9]\d{9}$' group by h.phone
)
select count(*) filter (where any_blr and not any_other)                                   as bangalore_only_numbers,
       count(*) filter (where any_blr and any_other)                                       as bangalore_and_other_city_kept,
       count(*) filter (where any_blr and not any_other
                          and exists (select 1 from calldesk.exclusions x where x.phone = p.phone)) as already_excluded,
       (select count(*) from calldesk.queue q where q.list_date >= calldesk.today()
          and q.phone in (select phone from p where any_blr and not any_other))           as in_todays_lists,
       (select count(*) from calldesk.followups f
          where f.phone in (select phone from p where any_blr and not any_other))         as in_followups
  from p;

-- ---------- STEP 2: apply ----------
begin;
set local statement_timeout = '5min';
with blr as (select '(koramangala|whitefield|bangalore|bengaluru|indiranagar|hsr layout|jayanagar|hebbal|electronic city|marathahalli|yelahanka|banashankari)' re),
hits as (
  select calldesk.norm_phone(client_phone) phone, sales_unit unit from vetbuddy.sales where client_phone is not null
  union all select phone, last_unit from vetbuddy.sales_old_summary
  union all select calldesk.norm_phone(phone), clinic from calldesk.appointments
  union all select calldesk.norm_phone(phone), unit from calldesk.leads
),
p as (
  select h.phone,
         bool_or(coalesce(h.unit, '') ~* (select re from blr)) any_blr,
         bool_or(coalesce(h.unit, '') <> '' and coalesce(h.unit, '') !~* (select re from blr)) any_other
    from hits h where h.phone ~ '^[6-9]\d{9}$' group by h.phone
),
ins as (
  insert into calldesk.exclusions (phone, reason, note, added_by)
  select phone, 'other', 'Bangalore customer (billed / booked only at a Bangalore clinic)', 'Bangalore block 11-Dec-2026'
    from p where any_blr and not any_other
  on conflict (phone) do nothing
  returning 1)
select count(*) as numbers_added_to_exclusions from ins;
select calldesk.exclusions_clean() as cleaned;   -- today's untouched rows + follow-ups
commit;

-- ---------- Undo (only if ever needed) ----------
--   delete from calldesk.exclusions where added_by = 'Bangalore block 11-Dec-2026';
