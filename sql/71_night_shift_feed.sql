-- =====================================================================
-- 71  Night Shift calling sheet: Corefactor INBOUND calls between two times (14 Dec 2026)
--   The sheet (gsheet/night_shift/Code.gs) asks every 3 minutes from 6 PM to 2 AM for that night's inbound
--   Corefactor calls (live webhook rows only). Small answer: inbound calls of one night, no recordings.
--   Same secret token as the "Corefactor live calls" sheet (calldesk.settings 'sheet_feed').
--   Columns: Call time, Customer phone, Customer name, Call status, Answered, Duration (s), Talk time (s),
--            Agent (Call Desk name or the agent number), IVR option, Unit (Call Desk list)
--   Run in pgAdmin (F5). Read-only: only creates a function.
-- =====================================================================
create or replace function public.night_cf_inbound(p_token text, p_from timestamp, p_to timestamp) returns jsonb
language plpgsql stable security definer set search_path = calldesk, public as $f$
begin
  if p_token is null or p_token <> (select value->>'token' from calldesk.settings where key = 'sheet_feed') then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  if p_to - p_from > interval '12 hours' then
    raise exception 'window too long';
  end if;
  return jsonb_build_object('at', to_char(now() at time zone 'Asia/Kolkata', 'DD Mon HH24:MI'), 'rows', coalesce((
    select jsonb_agg(jsonb_build_array(
             to_char(k.call_at, 'YYYY-MM-DD HH24:MI:SS'), k.phone, coalesce(nullif(k.customer_name, ''), q.client, ''),
             coalesce(k.status, ''), case when k.answered then 'Yes' else 'No' end,
             coalesce(k.duration_s, 0), coalesce(k.talk_s, 0),
             coalesce(am.name, k.agent, ''), coalesce(k.dtmf, ''), coalesce(q.unit, ''))
           order by k.call_at)
      from calldesk.calls k
      left join (select ci.id, ca.name from calldesk.agent_call_ids ci join calldesk.agents ca on ca.id = ci.agent_id) am
             on am.id = (case when k.agent ~ '^\+?[0-9 -]{10,}$' then right(regexp_replace(k.agent, '\D', '', 'g'), 10)
                              else lower(trim(k.agent)) end)
      left join lateral (select client, unit from calldesk.queue where phone = k.phone order by list_date desc limit 1) q on true
     where k.source = 'Corefactor' and k.direction = 'in' and k.call_key like 'live:%'
       and k.call_at >= p_from and k.call_at < p_to), '[]'::jsonb));
end $f$;
revoke all on function public.night_cf_inbound(text, timestamp, timestamp) from public;
grant execute on function public.night_cf_inbound(text, timestamp, timestamp) to anon, authenticated;

-- check: inbound calls in the last 6 hours (should show a number, no error)
select jsonb_array_length(public.night_cf_inbound((select value->>'token' from calldesk.settings where key = 'sheet_feed'),
       (now() at time zone 'Asia/Kolkata') - interval '6 hours', now() at time zone 'Asia/Kolkata') -> 'rows') as inbound_calls_last_6h;
