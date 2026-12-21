--print appointment types this month
select appt_type, count(*) n, count(*) filter (where status ~* 'no.?show') noshow from calldesk.appointments where appt_date >= date_trunc('month', current_date) and appt_date < current_date group by 1 order by 2 desc limit 40
;;
--print appointments loaded by month
select to_char(appt_date,'YYYY-MM') m, count(*) n, count(*) filter (where status ~* 'no.?show') noshow, count(distinct appt_date) days from calldesk.appointments group by 1 order by 1
;;
--print plan categories
select plan_category, plan_subcategory is null nosub, count(*) n, min(sale_date) a, max(sale_date) b from vetbuddy.sales group by 1,2 order by 3 desc limit 40
;;
--print ref_category columns
select string_agg(attname, ' ' order by attnum) cols from pg_attribute where attrelid=to_regclass('vetbuddy.ref_category') and attnum>0 and not attisdropped
;;
--print other services items
select item_name, count(*) n from vetbuddy.sales where plan_category in ('Other Services','Services') group by 1 order by 2 desc limit 30
;;
--print vaccine item names, last 13 months
select item_name, count(*) n, max(sale_date) last from vetbuddy.sales where (plan_category ilike 'vaccin%' or item_name ~* 'vaccin') and sale_date > current_date-400 group by 1 order by 2 desc limit 45
;;
--print vaccine item names, before
select item_name, count(*) n, max(sale_date) last from vetbuddy.sales where (plan_category ilike 'vaccin%' or item_name ~* 'vaccin') and sale_date <= current_date-400 group by 1 order by 2 desc limit 45
