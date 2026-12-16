--print totals by direction (16 Sep - 16 Dec 2026)
select direction, count(*) calls, count(*) filter (where answered) answered,
       round(sum(coalesce(talk_s,0)) filter (where answered)/60.0) talk_min,
       round(sum(coalesce(duration_s,0)) filter (where answered)/60.0) answered_duration_min,
       count(*) filter (where answered and talk_s is null) answered_no_talk_value
from calldesk.calls where source='Corefactor' and call_at >= timestamp '2026-09-16' and call_at < timestamp '2026-12-17'
group by rollup(direction) order by 1
;;
--print by month and direction
select to_char(call_at,'YYYY-MM') m, direction, count(*) filter (where answered) answered,
       round(sum(coalesce(talk_s,0)) filter (where answered)/60.0) talk_min, count(distinct call_at::date) days
from calldesk.calls where source='Corefactor' and call_at >= timestamp '2026-09-16' and call_at < timestamp '2026-12-17'
group by 1,2 order by 1,2
;;
--print days with no Corefactor calls in the window (data gaps)
select d::date from generate_series(date '2026-09-16', date '2026-12-16', interval '1 day') d
where not exists (select 1 from calldesk.calls c where c.source='Corefactor' and c.call_at::date = d::date) order by 1
;;
--print by agent
select case when agent ~ '^[+0-9 -]{10,}$' then 'Agent ending ' || right(regexp_replace(agent,'\D','','g'),4) else agent end agent,
       round(sum(coalesce(talk_s,0)) filter (where answered and direction='in')/60.0) in_min,
       round(sum(coalesce(talk_s,0)) filter (where answered and direction='out')/60.0) out_min,
       round(sum(coalesce(talk_s,0)) filter (where answered)/60.0) total_min,
       count(*) filter (where answered) answered_calls
from calldesk.calls where source='Corefactor' and call_at >= timestamp '2026-09-16' and call_at < timestamp '2026-12-17'
group by 1 order by total_min desc nulls last limit 80
