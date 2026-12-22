--print scripts in the database
select to_regprocedure('public.pd_day(text,text,bigint)') is not null s77, exists (select 1 from information_schema.columns where table_schema='paw' and table_name='items' and column_name='kind') s76, to_regclass('paw.old_unit') is not null s75
