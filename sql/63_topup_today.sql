-- After sql/63: top up TODAY's lists to 200 per agent (6 Dec 2026). Run in pgAdmin (F5); takes up to a few minutes.
-- Rows an agent has already touched (dialed, called, marked, noted) stay exactly as they are; only untouched rows are rebuilt
-- with the new rules, then everyone is balanced to 200. Agents should refresh the page after it finishes.
set statement_timeout = '10min';
select calldesk.build_list(null, true);
select calldesk.rebalance_today(null, true);
-- check: numbers per agent today (should be 200 each)
select a.name, array_to_string(a.units, ', ') units, count(q.id) on_list
  from calldesk.agents a left join calldesk.queue q on q.agent_id = a.id and q.list_date = calldesk.today()
 where a.active and a.role = 'agent'
 group by 1, 2 order by 3;
