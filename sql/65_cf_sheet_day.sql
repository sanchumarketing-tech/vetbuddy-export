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
    -- recording link and Corefactor ID come from the live webhook (calldesk.cf_live_raw), matched by phone + start time (5 s)
    with r as (
      select right(regexp_replace(coalesce(body->>'lead_mobile', ''), '\D', '', 'g'), 10) ph,
             left(body->>'start_time', 19)::timestamp st, coalesce(body->>'audio_file_name', '') rec, coalesce(body->>'unique_id', '') uid
        from calldesk.cf_live_raw
       where kind = 'call' and received_at >= d - 1 and received_at < d + 2
         and body->>'start_time' ~ '^\d{4}-\d{2}-\d{2}.\d{2}:\d{2}:\d{2}'),
    k as (
      select distinct on (c.call_key) c.*, r.rec, r.uid
        from calldesk.calls c
        left join r on r.ph = c.phone and r.st between c.call_at - interval '5 seconds' and c.call_at + interval '5 seconds'
       where c.source = 'Corefactor' and c.call_at >= d and c.call_at < d + 1
       order by c.call_key, abs(extract(epoch from r.st - c.call_at)) nulls last)
    select jsonb_agg(jsonb_build_array(
             to_char(k.call_at, 'YYYY-MM-DD HH24:MI:SS'), coalesce(k.direction, ''), k.phone, coalesce(q.client, ''),
             coalesce(k.agent, ''), coalesce(g.name, ''), coalesce(q.unit, ''), coalesce(k.status, ''),
             case when k.answered then 'Yes' else 'No' end, coalesce(k.duration_s, 0), coalesce(k.talk_s, 0),
             coalesce(nullif(k.recording, ''), k.rec, ''),
             coalesce(nullif(k.uid, ''), substring(k.recording from 'callId=([^&]+)'), substring(k.rec from 'callId=([^&]+)'), ''))
           order by k.call_at)
      from k
      left join calldesk.queue q on q.list_date = d and q.phone = k.phone
      left join calldesk.agents g on g.id = q.agent_id), '[]'::jsonb));
end $f$;
revoke all on function public.cf_sheet_day(text, date) from public;
grant execute on function public.cf_sheet_day(text, date) to anon, authenticated;

-- the token for the sheet
select value->>'token' as "COPY THIS TOKEN" from calldesk.settings where key = 'sheet_feed';
