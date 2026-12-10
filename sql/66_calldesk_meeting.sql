-- 10 Dec 2026: Meeting button for agents - the same rules as the Break button.
-- A meeting closes the agent's open customer card (no 12-minute warning), locks the list and Call buttons until it is
-- ended, has its own 60-minute daily allowance shown on screen, is closed automatically after 3 hours, and team leads
-- see who is in a meeting. Breaks and meetings share calldesk.agent_breaks (new column kind: 'break' | 'meeting');
-- only one of them can be open at a time. cd_break keeps working exactly as before (it only counts kind = 'break').
-- Also add "cd_meeting" to ALLOWED in calldesk/api/rpc.py.

alter table calldesk.agent_breaks add column if not exists kind text not null default 'break';

create or replace function calldesk.pause_(p_kind text, p_action text)
 returns jsonb language plpgsql security definer set search_path to 'calldesk', 'public' as $$
declare m calldesk.agents := calldesk.me(); day0 timestamptz := (calldesk.today()::timestamp at time zone 'Asia/Kolkata');
begin
  if m.id is null then raise exception 'not allowed' using errcode = '42501'; end if;
  -- a break / meeting left open for more than 3 hours is a closed browser, not a break
  update calldesk.agent_breaks set ended_at = started_at + interval '3 hours' where ended_at is null and started_at < now() - interval '3 hours';
  if p_action = 'list' then
    if m.role <> 'lead' then raise exception 'not allowed' using errcode = '42501'; end if;
    return jsonb_build_object(
      'now', coalesce((select jsonb_agg(jsonb_build_object('agent_id', b.agent_id, 'agent', a.name,
                 'since', to_char(b.started_at at time zone 'Asia/Kolkata', 'YYYY-MM-DD"T"HH24:MI:SS'),
                 'minutes', floor(extract(epoch from now() - b.started_at) / 60)::int) order by b.started_at)
               from calldesk.agent_breaks b join calldesk.agents a on a.id = b.agent_id where b.ended_at is null and b.kind = p_kind), '[]'::jsonb),
      'today', coalesce((select jsonb_object_agg(x.agent_id::text, jsonb_build_object('n', x.n, 'minutes', x.mins)) from (
                 select agent_id, count(*) n, round(sum(extract(epoch from coalesce(ended_at, now()) - started_at)) / 60)::int mins
                   from calldesk.agent_breaks where started_at >= day0 and kind = p_kind group by 1) x), '{}'::jsonb));
  end if;
  -- only one pause at a time (a break or a meeting)
  if p_action = 'start' and not exists (select 1 from calldesk.agent_breaks where agent_id = m.id and ended_at is null) then
    update calldesk.card_time set closed_at = now() where agent_id = m.id and closed_at is null;   -- no 12-minute warning
    insert into calldesk.agent_breaks (agent_id, kind) values (m.id, p_kind);
  elsif p_action = 'end' then
    update calldesk.agent_breaks set ended_at = now() where agent_id = m.id and ended_at is null and kind = p_kind;
  end if;
  return (select jsonb_build_object(
      'kind', p_kind,
      'on_break', exists (select 1 from calldesk.agent_breaks where agent_id = m.id and ended_at is null and kind = p_kind),
      'busy_other', exists (select 1 from calldesk.agent_breaks where agent_id = m.id and ended_at is null and kind <> p_kind),
      'since', (select to_char(started_at at time zone 'Asia/Kolkata', 'YYYY-MM-DD"T"HH24:MI:SS') from calldesk.agent_breaks where agent_id = m.id and ended_at is null and kind = p_kind limit 1),
      'today_minutes', coalesce((select round(sum(extract(epoch from coalesce(ended_at, now()) - started_at)) / 60)::int
                                   from calldesk.agent_breaks where agent_id = m.id and started_at >= day0 and kind = p_kind), 0),
      'today_breaks', (select count(*) from calldesk.agent_breaks where agent_id = m.id and started_at >= day0 and kind = p_kind)));
end $$;
revoke all on function calldesk.pause_(text, text) from public, anon, authenticated;

create or replace function public.cd_break(p_action text default 'status')
 returns jsonb language sql security definer set search_path to 'calldesk', 'public' as $$ select calldesk.pause_('break', p_action) $$;
create or replace function public.cd_meeting(p_action text default 'status')
 returns jsonb language sql security definer set search_path to 'calldesk', 'public' as $$ select calldesk.pause_('meeting', p_action) $$;
revoke all on function public.cd_break(text) from public;
revoke all on function public.cd_meeting(text) from public;
grant execute on function public.cd_break(text) to anon, authenticated;
grant execute on function public.cd_meeting(text) to anon, authenticated;
