-- Undo sql/64: takes the "appointment coming up" rule out of calldesk.build_list again (the rest of the function is untouched).
do $u$
declare src text := pg_get_functiondef('calldesk.build_list(date, boolean)'::regprocedure); a int; b int;
begin
  a := position('  -- 7 Dec 2026: customer already has a VetBuddy appointment' in src);
  if a = 0 then raise notice 'rule not found - nothing changed'; return; end if;
  b := position('  -- the loop (17 Nov 2026): no number leaves.' in src);
  execute substr(src, 1, a - 1) || substr(src, b);
  raise notice 'rule removed';
end $u$;
