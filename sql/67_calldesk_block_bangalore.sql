-- 67  Bangalore numbers out of the Call Desk (11 Dec 2026) - run once in pgAdmin (F5)
--   Bangalore customer = billed / booked / lead ONLY at a Bangalore clinic, never at any other Sanchu clinic.
--   They go on the exclusion list (reason 'other'), so no list, top-up, follow-up or call-back brings them back.
--   Undo: delete from calldesk.exclusions where added_by = 'Bangalore block 11-Dec-2026';
begin;
set local statement_timeout = '5min';

create temp table t_blr on commit drop as
with hits as (
  select calldesk.norm_phone(client_phone) phone, sales_unit unit from vetbuddy.sales where client_phone is not null
  union all select phone, last_unit from vetbuddy.sales_old_summary
  union all select calldesk.norm_phone(phone), clinic from calldesk.appointments
  union all select calldesk.norm_phone(phone), unit from calldesk.leads
), p as (
  select phone,
         bool_or(coalesce(unit, '') ~* 'koramangala|whitefield|bangalore|bengaluru|indiranagar|hsr layout|jayanagar|hebbal|electronic city|marathahalli|yelahanka|banashankari') any_blr,
         bool_or(coalesce(unit, '') <> '' and coalesce(unit, '') !~* 'koramangala|whitefield|bangalore|bengaluru|indiranagar|hsr layout|jayanagar|hebbal|electronic city|marathahalli|yelahanka|banashankari') any_other
    from hits where phone ~ '^[6-9]\d{9}$' group by phone
)
select phone, any_other from p where any_blr;

create temp table t_res on commit drop as
select (select count(*) from t_blr where not any_other) bangalore_only_numbers,
       (select count(*) from t_blr where any_other)     kept_also_visited_other_city,
       (select count(*) from calldesk.queue q where q.list_date >= calldesk.today()
          and q.phone in (select phone from t_blr where not any_other)) in_todays_lists_before,
       (select count(*) from calldesk.followups f
          where f.phone in (select phone from t_blr where not any_other)) in_followups_before;

with ins as (
  insert into calldesk.exclusions (phone, reason, note, added_by)
  select phone, 'other', 'Bangalore customer (billed / booked only at a Bangalore clinic)', 'Bangalore block 11-Dec-2026'
    from t_blr where not any_other
  on conflict (phone) do nothing
  returning 1)
select count(*) from ins;

select r.*,
       (select count(*) from calldesk.exclusions where added_by = 'Bangalore block 11-Dec-2026') added_to_exclusions,
       calldesk.exclusions_clean() cleaned_today_and_followups
  from t_res r;
commit;
