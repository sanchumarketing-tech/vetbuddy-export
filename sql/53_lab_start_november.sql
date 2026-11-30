-- 30 Nov 2026 (applied live): the Lab Desk shows only abnormal reports from 1 November 2026.
-- lab.refresh() reads reports from lab.settings 'start_date' (was 2026-10-28). Board after refresh: 64 pets (was 96).
update lab.settings set value = '2026-11-01' where key = 'start_date';
select lab.refresh();
