-- =====================================================================
-- 64  Call Desk: no sales / reminder call when the customer already has an appointment coming up (7 Dec 2026)
--   Case: vaccine due 4 Dec -> called 5 Dec (booked for 9 Dec in VetBuddy, marked "called"), but the
--   3rd-day vaccine reminder brought the number back on 7 Dec. Vaccine reminders skip the 7-day rest and only
--   stopped when the agent picked "Booked".
--   New rule in calldesk.build_list (built on the LIVE function = sql/63, only one statement added):
--     a number with a VetBuddy appointment from today to 30 days ahead (not cancelled / no show) gets NO call,
--     except: the appointment reminder itself, tomorrow's appointment, the customer's missed call,
--     report ready, after surgery.
--   Also removes such numbers from TODAY's lists (only rows nobody has touched) and tops lists back up to 200.
--   Run in pgAdmin (F5). Undo: sql/64_undo.sql
-- =====================================================================
begin;
set local statement_timeout = '5min';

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
    raise notice 'build_list already has the rule - nothing changed';
    return;
  end if;
  if position(anchor in src) = 0 then
    raise exception 'build_list: anchor line not found - nothing changed';
  end if;
  execute replace(src, anchor, rule || anchor);
  raise notice 'build_list patched';
end $patch$;

-- today's lists: take off untouched numbers that have an appointment coming up (same exceptions)
with up as (
  select distinct calldesk.norm_phone(ap.phone) phone from calldesk.appointments ap
   where ap.appt_date between calldesk.today() and calldesk.today() + 30 and coalesce(ap.status, '') !~* 'cancel|no ?show'),
gone as (
  delete from calldesk.queue q using up
   where q.list_date = calldesk.today() and q.phone = up.phone
     and q.called_at is null and q.dialed_at is null and q.attempted_at is null and q.skipped_at is null
     and q.outcome is null and q.note is null
     and not exists (select 1 from jsonb_array_elements(q.reasons) e
                      where e->>'type' in ('appt_reminder', 'appt_tomorrow', 'missed_call', 'report_ready', 'post_surgery'))
  returning 1)
select count(*) as "removed from today's lists (appointment coming up)" from gone;

commit;

-- fill the lists back up to 200 (rows already touched stay as they are)
set statement_timeout = '10min';
select calldesk.rebalance_today(null, true);
