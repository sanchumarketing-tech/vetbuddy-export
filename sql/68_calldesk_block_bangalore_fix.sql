-- 68  Bangalore numbers out of the Call Desk - corrected (11 Dec 2026). Run once in pgAdmin (F5) - the last result shows the counts.
--   67 found nothing: Bangalore bills carry unit 'UNMAPPED'; the clinic name is in vetbuddy.sales.billed_clinic.
--   Bangalore customer = billed at Koramangala / Koramangala 2 / Whitefield (or a lead / appointment there)
--   and never at a Chennai / Coimbatore / Madurai clinic (bills with no clinic name are ignored).
--   They go on the exclusion list, which the insert guard (57) and every list / top-up / follow-up already check.
--   Undo: delete from calldesk.exclusions where added_by = 'Bangalore block 11-Dec-2026';
set statement_timeout = '5min';
drop table if exists t_blr;
create temp table t_blr as
with hits as (
  select calldesk.norm_phone(client_phone) phone, coalesce(nullif(billed_clinic, ''), sales_unit) u from vetbuddy.sales where client_phone is not null
  union all select calldesk.norm_phone(phone), clinic from calldesk.appointments
  union all select calldesk.norm_phone(phone), unit from calldesk.leads
)
select phone from hits where phone ~ '^[6-9]\d{9}$'
group by phone
having bool_or(coalesce(u, '') ~* 'koramangala|whitefield|bangalore|bengaluru')
   and not bool_or(coalesce(u, '') <> '' and u !~* 'unmapped' and u !~* 'koramangala|whitefield|bangalore|bengaluru');
insert into calldesk.exclusions (phone, reason, note, added_by)
select phone, 'other', 'Bangalore customer (billed / booked only at a Bangalore clinic)', 'Bangalore block 11-Dec-2026'
  from t_blr on conflict (phone) do nothing;
select (select count(*) from t_blr) bangalore_numbers,
       (select count(*) from calldesk.exclusions where added_by = 'Bangalore block 11-Dec-2026') on_exclusion_list,
       calldesk.exclusions_clean() removed_from_today_and_followups;
