--print appointments coverage
select column_name from information_schema.columns where table_schema='calldesk' and table_name='appointments' order by ordinal_position
