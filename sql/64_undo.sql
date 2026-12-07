-- Undo sql/64: no more appointment check (build_list rule taken out, guard trigger and functions dropped).
begin;
drop trigger if exists queue_appt_guard on calldesk.queue;
do $u$
declare src text := pg_get_functiondef('calldesk.build_list(date, boolean)'::regprocedure); a int; b int;
begin
  a := position('  -- 7 Dec 2026: customer already has a VetBuddy appointment' in src);
  if a = 0 then raise notice 'build_list rule not found'; return; end if;
  b := position('  -- the loop (17 Nov 2026): no number leaves.' in src);
  execute substr(src, 1, a - 1) || substr(src, b);
  raise notice 'build_list rule removed';
end $u$;
drop function if exists calldesk.appt_guard();
drop function if exists calldesk.drop_booked(date);
drop function if exists calldesk.appt_ok_reasons(jsonb);
drop function if exists calldesk.has_upcoming_appt(text, date);
commit;
