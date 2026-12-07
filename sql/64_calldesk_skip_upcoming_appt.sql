-- =====================================================================
-- 64  Call Desk: a customer with a VetBuddy appointment coming up is NOT called (7 Dec 2026)
--   Case: vaccine due 4 Dec -> called 5 Dec and booked in VetBuddy for 9 Dec (marked "called", not "booked"),
--   but the 3rd-day vaccine reminder brought the number back on 7 Dec.
--   VetBuddy appointments (2 days back .. 14 days ahead) are loaded into calldesk.appointments every morning
--   (7:23) and at 1 PM. From now on, checked like DND / deceased:
--     "Appointment coming up" = an appointment for that phone from today up to 30 days ahead, not cancelled / no show.
--     Such a number gets NO call, except: the appointment reminder itself, tomorrow's appointment,
--     the customer's own missed call, report ready, after surgery.
--   1. calldesk.has_upcoming_appt(phone, day)            the check
--   2. guard trigger on calldesk.queue (like the DND / deceased guard): such a row is never added - by the list build,
--      the balancing, check-ins or anything else
--   3. calldesk.build_list (the LIVE function = sql/63) gets the same rule before its loop - one statement added
--   4. calldesk.drop_booked(day): takes such numbers off that day's lists (rows nobody touched yet) and clears their
--      waiting follow-ups (the appointment IS the follow-up; a no-show comes back through "appt_after").
--      Run after every appointment load (calldesk_load.py), and now for today, then lists are topped up to 200.
--   Run in pgAdmin (F5). Undo: sql/64_undo.sql
-- =====================================================================
begin;
set local statement_timeout = '5min';

create index if not exists appointments_phone_date on calldesk.appointments (calldesk.norm_phone(phone), appt_date);

create or replace function calldesk.has_upcoming_appt(p text, d date default null) returns boolean
language sql stable security definer set search_path = calldesk, public as $$
  select exists (select 1 from calldesk.appointments ap
                  where calldesk.norm_phone(ap.phone) = calldesk.norm_phone(p)
                    and ap.appt_date between coalesce(d, calldesk.today()) and coalesce(d, calldesk.today()) + 30
                    and coalesce(ap.status, '') !~* 'cancel|no ?show')
$$;

-- reasons that still go ahead when an appointment is coming up
create or replace function calldesk.appt_ok_reasons(r jsonb) returns boolean
language sql immutable as $$
  select exists (select 1 from jsonb_array_elements(coalesce(r, '[]'::jsonb)) e
                  where e->>'type' in ('appt_reminder', 'appt_tomorrow', 'missed_call', 'report_ready', 'post_surgery'))
$$;

create or replace function calldesk.appt_guard() returns trigger
language plpgsql security definer set search_path = calldesk, public as $$
begin
  if calldesk.has_upcoming_appt(new.phone, new.list_date) and not calldesk.appt_ok_reasons(new.reasons) then
    return null;   -- not added: the customer already has an appointment coming up
  end if;
  return new;
end $$;
drop trigger if exists queue_appt_guard on calldesk.queue;
create trigger queue_appt_guard before insert on calldesk.queue for each row execute function calldesk.appt_guard();

create or replace function calldesk.drop_booked(p_day date default null) returns jsonb
language plpgsql security definer set search_path = calldesk, public as $$
declare d date := coalesce(p_day, calldesk.today()); n_list int; n_fu int;
begin
  with up as (
    select distinct calldesk.norm_phone(ap.phone) phone from calldesk.appointments ap
     where ap.appt_date between d and d + 30 and coalesce(ap.status, '') !~* 'cancel|no ?show'),
  gone as (
    delete from calldesk.queue q using up
     where q.list_date = d and q.phone = up.phone
       and q.called_at is null and q.dialed_at is null and q.attempted_at is null and q.skipped_at is null
       and q.outcome is null and q.note is null
       and not calldesk.appt_ok_reasons(q.reasons)
    returning 1)
  select count(*) into n_list from gone;
  with up as (
    select distinct calldesk.norm_phone(ap.phone) phone from calldesk.appointments ap
     where ap.appt_date between d and d + 30 and coalesce(ap.status, '') !~* 'cancel|no ?show'),
  gone as (delete from calldesk.followups f using up where f.phone = up.phone returning 1)
  select count(*) into n_fu from gone;
  return jsonb_build_object('day', d, 'removed_from_lists', n_list, 'followups_cleared', n_fu);
end $$;
revoke all on function calldesk.drop_booked(date) from public;
grant execute on function calldesk.drop_booked(date), calldesk.has_upcoming_appt(text, date) to vb_loader;

-- build_list: the same rule before its loop (built on the live function, one statement added)
do $patch$
declare
  src text := pg_get_functiondef('calldesk.build_list(date, boolean)'::regprocedure);
  anchor text := '  -- the loop (17 Nov 2026): no number leaves. From the last list day:';
  rule text := $r$  -- 7 Dec 2026: customer already has a VetBuddy appointment from today up to 30 days ahead (not cancelled / no show):
  --   no call, except the appointment reminder, tomorrow's appointment, missed call, report ready and after surgery
  delete from t_cand c
   using (select distinct calldesk.norm_phone(ap.phone) phone from calldesk.appointments ap
           where ap.appt_date between d and d + 30 and coalesce(ap.status, '') !~* 'cancel|no ?show') u
   where u.phone = c.phone and c.type not in ('appt_reminder', 'appt_tomorrow', 'missed_call', 'report_ready', 'post_surgery');
$r$;
begin
  if position('7 Dec 2026: customer already has a VetBuddy appointment' in src) > 0 then
    raise notice 'build_list already has the rule';
  elsif position(anchor in src) = 0 then
    raise exception 'build_list: anchor line not found - nothing changed';
  else
    execute replace(src, anchor, rule || anchor);
    raise notice 'build_list patched';
  end if;
end $patch$;

-- today: take booked customers off the lists
select calldesk.drop_booked(null) as "today";

commit;

-- fill the lists back up to 200 (rows already touched stay as they are)
set statement_timeout = '10min';
select calldesk.rebalance_today(null, true);
