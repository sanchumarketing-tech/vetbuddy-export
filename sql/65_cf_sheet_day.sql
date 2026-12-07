-- =====================================================================
-- 65  "Corefactor live calls" Google Sheet: one call returns a whole day of Corefactor calls (7 Dec 2026)
--   The sheet stopped on 24 Nov. New script (gsheet/corefactor_live/Code.gs) asks for today every 5 minutes
--   and yesterday once a day (Dump). Same secret token as the old feed (calldesk.settings 'sheet_feed').
--   Columns: Call time, Direction, Customer phone, Customer (Call Desk list), Agent number, Call Desk agent, Unit,
--            Call status, Answered, Duration (s), Talk time (s), Recording, Corefactor ID
--   Run in pgAdmin (F5). The last line shows the token to paste into the sheet (menu Live calls > Set token).
-- =====================================================================
create or replace function public.cf_sheet_day(p_token text, p_day date default null) returns jsonb
language plpgsql stable security definer set search_path = calldesk, public as $f$
declare d date := coalesce(p_day, calldesk.today());
begin
  if p_token is null or p_token <> (select value->>'token' from calldesk.settings where key = 'sheet_feed') then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  return jsonb_build_object('day', d, 'at', to_char(now() at time zone 'Asia/Kolkata', 'DD Mon HH24:MI'), 'rows', coalesce((
    select jsonb_agg(jsonb_build_array(
             to_char(k.call_at, 'YYYY-MM-DD HH24:MI:SS'), coalesce(k.direction, ''), k.phone, coalesce(q.client, ''),
             coalesce(k.agent, ''), coalesce(g.name, ''), coalesce(q.unit, ''), coalesce(k.status, ''),
             case when k.answered then 'Yes' else 'No' end, coalesce(k.duration_s, 0), coalesce(k.talk_s, 0),
             coalesce(k.recording, ''), coalesce(substring(k.recording from 'callId=([^&]+)'), ''))
           order by k.call_at)
      from calldesk.calls k
      left join calldesk.queue q on q.list_date = d and q.phone = k.phone
      left join calldesk.agents g on g.id = q.agent_id
     where k.source = 'Corefactor' and k.call_at >= d and k.call_at < d + 1), '[]'::jsonb));
end $f$;
revoke all on function public.cf_sheet_day(text, date) from public;
grant execute on function public.cf_sheet_day(text, date) to anon, authenticated;

-- the token for the sheet
select value->>'token' as "COPY THIS TOKEN" from calldesk.settings where key = 'sheet_feed';
