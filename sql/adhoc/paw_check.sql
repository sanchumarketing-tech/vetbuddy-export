--print sales columns
select string_agg(attname||':'||format_type(atttypid,atttypmod), ', ' order by attnum) cols from pg_attribute where attrelid='vetbuddy.sales'::regclass and attnum>0 and not attisdropped
;;
--print ref_unit columns
select string_agg(attname, ', ' order by attnum) cols from pg_attribute where attrelid=to_regclass('vetbuddy.ref_unit') and attnum>0 and not attisdropped
;;
--print unit values by year
select sales_unit, min(sale_date) a, max(sale_date) b, count(*) n from vetbuddy.sales group by 1 order by 4 desc limit 25
;;
--print unmapped invoice prefixes
select regexp_replace(invoice_no,'[0-9]+','#','g') f, min(sale_date) a, max(sale_date) b, count(*) n from vetbuddy.sales where sales_unit ilike '%unmapped%' group by 1 order by 4 desc limit 25
;;
--print phone_unit table
select string_agg(attname, ', ' order by attnum) cols, (select count(*) from calldesk.phone_unit) n from pg_attribute where attrelid=to_regclass('calldesk.phone_unit') and attnum>0 and not attisdropped
