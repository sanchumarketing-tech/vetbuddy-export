--print scripts in the database
select to_regprocedure('public.pd_day(text,text,bigint)') is not null s77, exists (select 1 from information_schema.columns where table_schema='paw' and table_name='items' and column_name='kind') s76, to_regclass('paw.old_unit') is not null s75, (select count(*) from paw.old_unit) old_units, (select max(at) at time zone 'Asia/Kolkata' from paw.runs) last_refresh
;;
--print live counts by list and split
select type, coalesce(kind,'') kind, count(distinct phone) clients from paw.items where state='live' group by grouping sets ((type),(type,kind)) order by 1, 3 desc
;;
--print dump
select type, count(distinct phone) clients from paw.items where state='dump' group by 1 order by 2 desc
