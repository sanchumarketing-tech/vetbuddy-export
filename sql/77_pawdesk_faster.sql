-- =====================================================================
-- 77  PawDesk: load once in the morning, keep it for the day (21 Dec 2026). Needs sql/76.
--   pd_day      the day's lists in one go; the page keeps them and does every filter, search and count itself, without the database.
--   pd_pulse    every 5 minutes, only what is new: notes and backend team calls.
--   paw.refresh_daily   the heavy morning job runs once a day (again only if it ran before 8 AM or without yesterday's bills), not 3+ times.
--   Counts are kept in paw.counts (written once after every morning refresh) instead of counting 47,000 clients on each click.
--   A list reads only its own rows, and "Backend Team called" comes with it, so one click = one short question to the database.
--   What the lists show does not change. Run once in pgAdmin on the Supabase database (F5). Safe to run again.
-- =====================================================================
do $$ begin
  if not exists (select 1 from information_schema.columns where table_schema = 'paw' and table_name = 'items' and column_name = 'kind') or to_regclass('paw.visits') is null then
    raise exception 'Please run 76_pawdesk_lists.sql first, then this file.';
  end if;
end $$;
begin;
set local client_min_messages = warning;

create index if not exists items_list on paw.items (state, type, unit) where state <> 'closed';
create index if not exists items_called on paw.items (state) where state <> 'closed' and calls_n > 0;
create table if not exists paw.counts (state text, unit text, type text, kind text, bucket text, n int not null, primary key (state, unit, type, kind, bucket));   -- unit '*' = all, '' = any
revoke all on paw.counts from public, anon, authenticated;

create or replace function paw.recount() returns trigger language plpgsql security definer set search_path = paw, public as $$
begin
  delete from paw.counts;
  insert into paw.counts
  select state, coalesce(unit, '*'), coalesce(type, ''), coalesce(kind, ''), coalesce(bucket, ''), count(distinct phone)
    from (select state, coalesce(unit, '?') unit, type, coalesce(kind, '-') kind, coalesce(bucket, '-') bucket, phone from paw.items where state <> 'closed') i
   group by grouping sets ((state), (state, type), (state, type, kind), (state, type, bucket), (state, type, kind, bucket),
                           (state, unit), (state, unit, type), (state, unit, type, kind), (state, unit, type, bucket), (state, unit, type, kind, bucket));
  return null;
end $$;
revoke all on function paw.recount() from public, anon, authenticated;
drop trigger if exists runs_recount on paw.runs;
create trigger runs_recount after insert on paw.runs for each statement execute function paw.recount();      -- paw.refresh() ends with a row in paw.runs

create or replace function public.pd_list(p_state text default 'live', p_type text default null, p_unit text default null, p_bucket text default null,
                                          p_show text default 'all', p_q text default null, p_offset int default 0, p_limit int default 200,
                                          p_called text[] default '{}', p_note text default null,
                                          p_note_from date default null, p_note_to date default null, p_kind text default null) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public set jit = off as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date; res jsonb; cu text[];
        q text := nullif(lower(trim(coalesce(p_q, ''))), '');
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  if p_state not in ('live', 'dump') then raise exception 'unknown list'; end if;
  us := paw.units_of(a);
  cu := case when p_unit is not null then case when us is null or p_unit = any (us) then array[p_unit] else '{}' end when us is null then array['*'] else us end;
  with cs as materialized (                -- numbers called: Runo up to last night + today's list
    select phone from paw.items where state = p_state and calls_n > 0 union select unnest(p_called)),
  ci as materialized (                     -- their rows
    select i.phone, i.type, i.unit from cs join paw.items i on i.phone = cs.phone and i.state = p_state and (us is null or i.unit = any (us))),
  g as materialized (                      -- one line per number, only the list asked for
    select i.phone, bool_or(i.calls_n > 0) or i.phone in (select phone from cs) called, max(i.score) score, min(i.due) filter (where i.due >= t) next_due
      from paw.items i
     where i.state = p_state and (us is null or i.unit = any (us)) and (p_unit is null or i.unit = p_unit)
       and (p_type is null or i.type = p_type) and (p_type is null or p_bucket is null or i.bucket = p_bucket) and (p_type is null or p_kind is null or i.kind = p_kind)
       and (q is null or lower(concat_ws(' ', i.client_name, i.pet_name, i.phone)) like '%' || q || '%')
     group by i.phone),
  nt as materialized (                     -- the last note of each number
    select distinct on (phone) phone, outcome, callback_date cb, (created_at at time zone 'Asia/Kolkata')::date noted,
           jsonb_build_object('outcome', outcome, 'callback_date', callback_date, 'note', note, 'by', agent_name, 'at', created_at) note
      from paw.notes order by phone, created_at desc),
  n as materialized (
    select g.*, x.note, coalesce(x.cb <= t, false) cb_due from g left join nt x using (phone)
     where (p_note is null or case p_note when 'none' then x.outcome is null when 'any' then x.outcome is not null else x.outcome = p_note end)
       and (p_note_from is null or x.noted >= p_note_from) and (p_note_to is null or x.noted <= p_note_to)),
  m as materialized (select count(*) match, count(*) filter (where called) match_called, count(*) filter (where cb_due) cb_due,
                            count(*) filter (where case p_show when 'red' then not called when 'green' then called when 'cb' then cb_due else true end) shown from n),
  pg as materialized (
    select f.*, row_number() over (order by called, cb_due desc, next_due nulls last, score desc, phone collate "C") rn from n f
     where case p_show when 'red' then not called when 'green' then called when 'cb' then cb_due else true end
     order by rn offset greatest(p_offset, 0) limit least(greatest(p_limit, 1), 500)),
  bk as materialized (                     -- last day the backend team called, within 7 days (day only)
    select phone, max(d) d from (
      select c.phone, c.call_at::date d from calldesk.calls c where c.phone in (select phone from pg) and c.source = 'Corefactor' and c.direction = 'out' and c.call_at >= t - 6 and c.call_at < t + 1
      union all select q2.phone, (q2.called_at at time zone 'Asia/Kolkata')::date from calldesk.queue q2
       where q2.list_date between t - 13 and t and q2.called_at >= ((t - 6)::timestamp at time zone 'Asia/Kolkata') and q2.phone in (select phone from pg)) z group by phone),
  k as materialized (select * from paw.counts where state = p_state and unit = any (cu))
  select jsonb_build_object(
    'today', t, 'me', jsonb_build_object('name', a.name, 'role', a.role, 'units', a.units),
    'vetbuddy_to', (select result ->> 'vetbuddy_to' from paw.runs order by id desc limit 1),
    'refreshed_at', (select max(at) from paw.runs),
    'types', coalesce((select jsonb_object_agg(type, jsonb_build_object('n', c, 'called', (select count(distinct ci.phone) from ci where ci.type = z.type and (p_unit is null or ci.unit = p_unit))))
                         from (select type, sum(n) c from k where type <> '' and kind = '' and bucket = '' group by type) z), '{}'),
    'buckets', coalesce((select jsonb_object_agg(bucket, c) from (select bucket, sum(n) c from k where type = 'churned' and kind = '' and bucket not in ('', '-') group by bucket) z), '{}'),
    'kinds', coalesce((select jsonb_object_agg(type, x) from (select type, jsonb_object_agg(kind, c) x from (
                 select type, kind, sum(n) c from k where kind not in ('', '-') and bucket = '' group by 1, 2) y group by type) z), '{}'),
    'units', coalesce((select jsonb_agg(jsonb_build_object('unit', unit, 'n', n) order by unit) from paw.counts
                        where state = p_state and type = '' and unit not in ('*', '?') and (us is null or unit = any (us))), '[]'),
    'all', jsonb_build_object('n', coalesce((select sum(n) from k where type = ''), 0), 'called', (select count(distinct phone) from ci where p_unit is null or unit = p_unit)),
    'match', m.match, 'match_called', m.match_called, 'cb_due', m.cb_due, 'shown', m.shown, 'has_backend', true,
    'rows', coalesce((select jsonb_agg(jsonb_build_object('phone', pg.phone, 'called', pg.called, 'note', pg.note, 'visits', (select v.visits from paw.visits v where v.phone = pg.phone),
                 'backend', (select bk.d from bk where bk.phone = pg.phone)) || d.x || jsonb_build_object('next_appt',
                 (select to_char(min(ap.appt_date), 'YYYY-MM-DD') from calldesk.appointments ap where calldesk.norm_phone(ap.phone) = pg.phone
                     and ap.appt_date between t and t + 30 and coalesce(ap.status, '') !~* 'cancel|no.?show')) order by pg.rn)
               from pg cross join lateral (
                 select jsonb_build_object('client_name', (array_agg(client_name order by id desc))[1], 'unit', (array_agg(unit order by id desc))[1], 'place', max(place), 'pets', string_agg(distinct pet_name, ', '),
                          'calls_n', max(calls_n), 'answered_n', max(answered_n), 'last_call_at', max(last_call_at), 'last_call_by', (array_agg(last_call_by order by last_call_at desc nulls last))[1],
                          'reasons', jsonb_agg(jsonb_build_object('type', type, 'pet', pet_name, 'reason', reason, 'due', due, 'bucket', bucket, 'kind', kind) order by due nulls last, id)) x
                   from paw.items where phone = pg.phone and state = p_state and (us is null or unit = any (us)) and (p_unit is null or unit = p_unit)) d), '[]')) into res from m;
  return res;
end $$;

create index if not exists items_churned on paw.items (score desc, id desc) where state = 'live' and type = 'churned';

-- part 'small' = every list except live churned; part 'churned' = 8,000 at a time, highest spend first, after (p_score, p_id)
create or replace function public.pd_day(p_part text default 'small', p_score text default null, p_id bigint default null) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public set jit = off as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date;
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  us := paw.units_of(a);
  if p_part = 'churned' then
    return (with x as materialized (
        select * from paw.items where state = 'live' and type = 'churned' and (us is null or unit = any (us)) and (p_id is null or (score, id) < (p_score::numeric, p_id))
         order by score desc, id desc limit 8000)
      select jsonb_build_object('ver', (select max(id) from paw.runs), 'n', count(*), 'score', min(x.score)::text, 'id', (array_agg(x.id order by x.score, x.id))[1],
        'rows', coalesce(jsonb_agg(jsonb_build_array(x.phone, x.client_name, x.unit, x.place, x.state, v.visits, x.calls_n, x.answered_n, x.last_call_at, x.last_call_by,
           jsonb_build_array(jsonb_build_array(x.type, x.pet_name, x.reason, x.due, x.bucket, x.kind, x.score, x.unit)))), '[]'))
      from x left join paw.visits v on v.phone = x.phone);
  end if;
  return (with i as materialized (select * from paw.items where state <> 'closed' and not (state = 'live' and type = 'churned') and (us is null or unit = any (us)))
    select jsonb_build_object('ver', (select max(id) from paw.runs), 'today', t, 'vetbuddy_to', (select result ->> 'vetbuddy_to' from paw.runs order by id desc limit 1),
      'churned', (select count(*) from paw.items where state = 'live' and type = 'churned' and (us is null or unit = any (us))),
      'appts', coalesce((select jsonb_object_agg(p, d) from (select calldesk.norm_phone(phone) p, min(appt_date) d from calldesk.appointments
                  where appt_date between t and t + 30 and coalesce(status, '') !~* 'cancel|no.?show' and calldesk.norm_phone(phone) is not null group by 1) q
                  where exists (select 1 from paw.items z where z.phone = q.p and z.state <> 'closed' and (us is null or z.unit = any (us)))), '{}'),
      'rows', coalesce((select jsonb_agg(r) from (
          select jsonb_build_array(i.phone, (array_agg(i.client_name order by i.id desc))[1], (array_agg(i.unit order by i.id desc))[1], max(i.place), i.state, max(v.visits),
             max(i.calls_n), max(i.answered_n), max(i.last_call_at), (array_agg(i.last_call_by order by i.last_call_at desc nulls last))[1],
             jsonb_agg(jsonb_build_array(i.type, i.pet_name, i.reason, i.due, i.bucket, i.kind, i.score, i.unit) order by i.due nulls last, i.id)) r
            from i left join paw.visits v on v.phone = i.phone group by i.phone, i.state) y), '[]')));
end $$;

-- what is new since p_since: last notes, backend team calls (the day only), and the version of the lists
create or replace function public.pd_pulse(p_since timestamptz default null) returns jsonb
language plpgsql stable security definer set search_path = paw, lab, public set jit = off as $$
declare a lab.agents := lab.me(); us text[]; t date := (now() at time zone 'Asia/Kolkata')::date; f timestamp;
begin
  if a.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  us := paw.units_of(a);
  f := greatest((t - 6)::timestamp, coalesce((p_since at time zone 'Asia/Kolkata') - interval '20 minutes', (t - 6)::timestamp));
  return jsonb_build_object('at', now(), 'ver', (select max(id) from paw.runs), 'today', t,
    'notes', coalesce((select jsonb_object_agg(phone, n) from (
        select distinct on (phone) phone, jsonb_build_object('outcome', outcome, 'callback_date', callback_date, 'note', note, 'by', agent_name, 'at', created_at) n
          from paw.notes x where (p_since is null or created_at > p_since - interval '1 minute')
           and exists (select 1 from paw.items i where i.phone = x.phone and i.state <> 'closed' and (us is null or i.unit = any (us))) order by phone, created_at desc) z), '{}'),
    'backend', coalesce((select jsonb_object_agg(phone, d) from (
        select phone, max(d) d from (
          select phone, call_at::date d from calldesk.calls where source = 'Corefactor' and direction = 'out' and call_at >= f and call_at < t + 1
          union all select phone, (called_at at time zone 'Asia/Kolkata')::date from calldesk.queue
           where list_date between t - 13 and t and called_at >= (f at time zone 'Asia/Kolkata')) c
         where exists (select 1 from paw.items i where i.phone = c.phone and i.state <> 'closed' and (us is null or i.unit = any (us))) group by phone) z), '{}'));
end $$;
revoke all on function public.pd_day(text, text, bigint), public.pd_pulse(timestamptz) from public;
grant execute on function public.pd_day(text, text, bigint), public.pd_pulse(timestamptz) to anon, authenticated;      -- each one checks the login itself

create or replace function paw.refresh_daily() returns jsonb language plpgsql volatile security definer set search_path = paw, public as $$
declare n timestamp := now() at time zone 'Asia/Kolkata'; l record;
begin
  select at at time zone 'Asia/Kolkata' ran, (result ->> 'vetbuddy_to')::date vb into l from paw.runs order by id desc limit 1;
  if l.ran::date = n::date and l.vb >= n::date - 1 and (l.ran::time >= '08:00' or n::time < '08:00') then
    return jsonb_build_object('skipped', 'already loaded today at ' || to_char(l.ran, 'HH24:MI'));
  end if;
  return paw.refresh();
end $$;
revoke all on function paw.refresh_daily() from public, anon, authenticated;
grant execute on function paw.refresh_daily() to vb_loader;

insert into paw.runs (result) select result from paw.runs order by id desc limit 1;      -- fills paw.counts now
analyze paw.items; analyze paw.counts;
commit;
notify pgrst, 'reload schema';
select 'Done - refresh PawDesk' as result, count(*) as saved_counts from paw.counts;
