-- =====================================================================
-- 73  PawDesk: "Backend Team called today / this week" on Sanchu Connect and Dump (21 Dec 2026)
--   pd_backend(numbers) gives the last day (today or the 6 days before) the backend team called each number:
--   a Corefactor outgoing call, or "Called" ticked in the Call Desk. Only the day - never the agent or the time.
--   Adds one function, changes nothing else. Run once in pgAdmin on the Supabase database (F5).
--   Undo: drop function public.pd_backend(text[]);
-- =====================================================================
create or replace function public.pd_backend(p_phones text[]) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, calldesk, public as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date;
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  if cardinality(p_phones) > 1000 then raise exception 'too many numbers'; end if;
  us := paw.units_of(a);
  return coalesce((select jsonb_object_agg(p.phone, x.d) from
      (select distinct i.phone from paw.items i where i.phone = any (p_phones) and i.state <> 'closed' and (us is null or i.unit = any (us))) p
      cross join lateral (select greatest(
          (select max(c.call_at)::date from calldesk.calls c where c.phone = p.phone and c.source = 'Corefactor' and c.direction = 'out'
              and c.call_at >= t - 6 and c.call_at < t + 1),
          (select max(q.called_at at time zone 'Asia/Kolkata')::date from calldesk.queue q where q.phone = p.phone and q.list_date between t - 13 and t
              and q.called_at >= ((t - 6)::timestamp at time zone 'Asia/Kolkata'))) d) x
    where x.d is not null), '{}');
end $$;
revoke all on function public.pd_backend(text[]) from public;
grant execute on function public.pd_backend(text[]) to anon, authenticated;      -- checks the login itself
notify pgrst, 'reload schema';
select 'Done - refresh PawDesk' as result;
