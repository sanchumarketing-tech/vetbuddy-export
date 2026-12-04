-- live definition of public.cd_agent_ids(p_id integer, p_ids text, p_email text) - exported from the database
CREATE OR REPLACE FUNCTION public.cd_agent_ids(p_id integer, p_ids text, p_email text DEFAULT NULL::text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'calldesk', 'public'
AS $function$
-- 27 Nov 2026: an agent's Corefactor number(s) / Runo line(s), so the Agent dashboard can name their calls.
-- p_id null = the agent just added, found by email.
declare m calldesk.agents := calldesk.me(); ids text[]; clash text; aid int := p_id;
begin
  if m.role is distinct from 'lead' then raise exception 'not allowed' using errcode = '42501'; end if;
  if aid is null then select id into aid from calldesk.agents where email = lower(trim(p_email)) and deleted_at is null; end if;
  if aid is null then raise exception 'This agent no longer exists - reload the page'; end if;
  select coalesce(array_agg(distinct v) filter (where v <> ''), '{}') into ids from (
    select case when length(regexp_replace(x, '\D', '', 'g')) >= 10 and x !~ '[A-Za-z]' then right(regexp_replace(x, '\D', '', 'g'), 10)
                else lower(regexp_replace(trim(x), '\s+', ' ', 'g')) end v
      from unnest(regexp_split_to_array(coalesce(p_ids, ''), '[,;\n]+')) x) s;
  select a.name || ' (' || ci.id || ')' into clash from calldesk.agent_call_ids ci join calldesk.agents a on a.id = ci.agent_id
   where ci.agent_id <> aid and a.deleted_at is null and ci.id = any (ids) limit 1;
  if clash is not null then raise exception 'Already given to %', clash; end if;
  update calldesk.agents set call_ids = ids where id = aid and deleted_at is null;
  delete from calldesk.agent_call_ids where agent_id = aid or id = any (ids);
  insert into calldesk.agent_call_ids (id, agent_id) select unnest(ids), aid;
  return jsonb_build_object('ok', true, 'ids', to_jsonb(ids));
end $function$
;
