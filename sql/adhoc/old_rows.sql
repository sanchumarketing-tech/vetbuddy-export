--print old rows: which clinic fields are filled
select extract(year from sale_date) yr, count(*) n, count(client_phone) ph, count(billed_clinic) bc, count(performed_clinic) pc, count(clinic_unit) cu, count(sales_unit) su,
       count(distinct right(regexp_replace(client_phone,'\D','','g'),10)) phones
from vetbuddy.sales group by 1 order by 1
;;
--print sample clinic values pre Dec 2025
select billed_clinic, performed_clinic, sales_unit, count(*) from vetbuddy.sales where sale_date < date '2025-12-20' group by 1,2,3 order by 4 desc limit 25
;;
--print other tables that may have old customer history
select table_schema, table_name, (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', table_schema, table_name), false, true, '')))[1]::text::bigint as rows
from information_schema.tables where table_schema in ('vetbuddy','calldesk') and table_type='BASE TABLE' order by 3 desc limit 40
