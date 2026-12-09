-- =====================================================================
-- 66  "Backend Call Log Live" Google Sheet: one day of Corefactor calls in the master's columns (9 Dec 2026)
--   Same data and the same mapping as the morning job that fills "Backend Call Log Report 2.xlsx"
--   (corefactor_from_db.py: tata_record + "same call pushed twice" check), straight from the webhook pushes
--   (calldesk.cf_live_raw), so the sheet can show today's calls every 5 minutes instead of next morning.
--   Script: gsheet/calllog_live/Code.gs. Same secret token as sql/65 (calldesk.settings 'sheet_feed').
--   Columns: Call Date, Call Type, Customer Name, Customer Number, Agent Name, Agent Number, DID Number,
--            Total Time, Talk Time, Start Time, End Time, Call Status, Notes, DTMF, Recording, ID, Credits Utilized
--   Read only. Run in pgAdmin (F5). The last line shows the token to paste into the sheet.
-- =====================================================================
create or replace function public.cf_master_day(p_token text, p_day date default null) returns jsonb
language plpgsql stable security definer set search_path = calldesk, public as $f$
declare d date := coalesce(p_day, calldesk.today());
begin
  if p_token is null or p_token <> (select value->>'token' from calldesk.settings where key = 'sheet_feed') then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  return jsonb_build_object('day', d, 'at', to_char(now() at time zone 'Asia/Kolkata', 'DD Mon HH24:MI'), 'rows', coalesce((
    with raw as (                                   -- the push, with a nested data / call object lifted up (flatten)
      select x.id, x.received_at,
             case when jsonb_typeof(x.body) = 'array' then x.body->0 else x.body end as b
        from calldesk.cf_live_raw x
       where x.kind = 'call' and x.received_at >= d - 1 and x.received_at < d + 2),
    flat as (
      select id, received_at,
             b || coalesce(case when jsonb_typeof(b->'data') = 'object' then b->'data' end, '{}')
               || coalesce(case when jsonb_typeof(b->'call') = 'object' then b->'call' end, '{}') as b
        from raw where jsonb_typeof(b) = 'object'),
    n as (                                          -- keys normalised like the Python job: 'start_time' -> 'starttime'
      select f.id, f.received_at,
             (select jsonb_object_agg(lower(regexp_replace(e.key, '[^A-Za-z0-9]', '', 'g')), e.value)
                from jsonb_each(f.b) e) as b
        from flat f),
    c as (
      select id, received_at, b,
             lower(coalesce(b->>'direction', '')) like 'out%' as out_,
             nullif(nullif(nullif(nullif(b->>'starttime', ''), 'None'), 'null'), 'NaN') as st
        from n where b ? 'uniqueid' and b ? 'direction'),
    r as (
      select c.*,
             coalesce(case when st ~ '^\d{4}-\d{2}-\d{2}' then left(st, 10)::date end,
                      (received_at at time zone 'Asia/Kolkata')::date) as day
        from c),
    one as (                                        -- the same call pushed twice -> the first push
      select distinct on (b->>'uniqueid') *
        from r where day = d
       order by b->>'uniqueid', id)
    select jsonb_agg(jsonb_build_array(
             coalesce(st, ''),
             case when out_ then 'Outbound' else 'Inbound' end,
             coalesce(nullif(b->>'leadname', ''), ''),
             coalesce(case when out_ then coalesce(nullif(b->>'tonumber', ''), b->>'leadmobile') else b->>'fromnumber' end, ''),
             '',                                    -- Agent Name: the webhook sends only the number (as in the master)
             coalesce(case when out_ then b->>'fromnumber' else b->>'tonumber' end, ''),
             coalesce(nullif(b->>'fromextension', ''), b->>'didnumber', ''),
             public.cf_hms(b->>'callduration'),
             public.cf_hms(b->>'talktimeduration'),
             coalesce(st, ''),
             coalesce(nullif(b->>'endtime', ''), ''),
             coalesce(b->>'callstatus', ''),
             coalesce(b->>'notes', ''),
             coalesce(b->>'dtmf', ''),
             coalesce(b->>'audiofilename', ''),
             coalesce(b->>'uniqueid', ''),
             coalesce(b->>'creditsutilized', ''))
           order by st, id)
      from one), '[]'::jsonb));
end $f$;

-- seconds -> HH:MM:SS (as the morning job writes Total Time / Talk Time)
create or replace function public.cf_hms(v text) returns text language sql immutable as $h$
  select case when v ~ '^\s*\d+(\.\d+)?\s*$'
              then lpad((floor(v::numeric)::bigint / 3600)::text, 2, '0') || ':' ||
                   lpad((floor(v::numeric)::bigint % 3600 / 60)::text, 2, '0') || ':' ||
                   lpad((floor(v::numeric)::bigint % 60)::text, 2, '0')
              else coalesce(v, '') end
$h$;

revoke all on function public.cf_master_day(text, date) from public;
grant execute on function public.cf_master_day(text, date) to anon, authenticated;

-- the token for the sheet (the same one the "Corefactor live calls" sheet uses)
select value->>'token' as "COPY THIS TOKEN" from calldesk.settings where key = 'sheet_feed';
