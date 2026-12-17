--print phone_unit table?
select table_schema, table_name from information_schema.tables where table_name ilike '%phone_unit%' or table_name ilike '%camp%' or table_name ilike '%wa_%'
;;
--print pool: unique valid phones by last unit (phone_unit if present)
with p as (
  select right(regexp_replace(client_phone,'\D','','g'),10) phone, max(sale_date) last_visit
  from vetbuddy.sales where client_phone is not null group by 1)
select coalesce(pu.unit, 'NO UNIT') unit, count(*) phones,
       count(*) filter (where not calldesk.is_blocked(p.phone)) not_blocked,
       count(*) filter (where p.last_visit >= current_date - 365) active_12m
from p left join calldesk.phone_unit pu on pu.phone = p.phone
where p.phone ~ '^[6-9][0-9]{9}$'
group by 1 order by 2 desc
