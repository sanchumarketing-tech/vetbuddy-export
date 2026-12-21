--print billed clinic by unit, all rows that have one
select billed_clinic, sales_unit, min(sale_date) a, max(sale_date) b, count(*) n from vetbuddy.sales where nullif(trim(billed_clinic),'') is not null group by 1,2 order by 5 desc limit 40
;;
--print exclusion reasons
select reason, added_by like 'Bangalore block%' blr, count(*) n from calldesk.exclusions group by 1,2 order by 3 desc limit 12
;;
--print appointment clinics
select clinic, count(*) n, max(appt_date) from calldesk.appointments group by 1 order by 2 desc limit 25
