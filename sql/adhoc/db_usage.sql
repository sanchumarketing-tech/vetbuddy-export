--print database size
select pg_size_pretty(pg_database_size(current_database())) db_size, pg_database_size(current_database()) bytes
;;
--print size by schema
select n.nspname schema, pg_size_pretty(sum(pg_total_relation_size(c.oid))) size, sum(pg_total_relation_size(c.oid)) bytes
from pg_class c join pg_namespace n on n.oid=c.relnamespace where c.relkind in ('r','m') group by 1 order by 3 desc limit 12
;;
--print top tables
select n.nspname||'.'||c.relname tbl, pg_size_pretty(pg_total_relation_size(c.oid)) total, c.reltuples::bigint approx_rows
from pg_class c join pg_namespace n on n.oid=c.relnamespace where c.relkind in ('r','m') and n.nspname not in ('pg_catalog','information_schema')
order by pg_total_relation_size(c.oid) desc limit 20
