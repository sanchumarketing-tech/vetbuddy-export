--print columns
select column_name, data_type from information_schema.columns where table_schema='vetbuddy' and table_name in ('sales_old_summary') order by ordinal_position
;;
--print units in old summary
select unit, count(*), min(last_visit), max(last_visit) from vetbuddy.sales_old_summary group by 1 order by 2 desc
