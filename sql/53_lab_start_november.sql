-- 30 Nov 2026 (applied live): the Lab Desk shows only abnormal reports from 1 November 2026.
-- lab.refresh() reads reports from lab.settings 'start_date' (was 2026-10-28). Board after refresh: 64 pets (was 96).
update lab.settings set value = '2026-11-01' where key = 'start_date';
select lab.refresh();

-- 30 Nov 2026 (applied live): the board takes reports up to YESTERDAY only - the lab fills Normal/Abnormal at the end of
-- the day, so today's rows come in the next morning. In lab.refresh(), the _r query:
--   where report_date >= d0                    ->   where report_date >= d0 and report_date < today
