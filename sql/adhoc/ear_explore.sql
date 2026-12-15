--print item names that look like ear services (counts only)
select item_name, goods_or_service, count(*) n, min(sale_date), max(sale_date)
from vetbuddy.sales
where (item_name ~* '\mear\M' or item_name ~* 'otic|otitis|aural|ear mite|earmite|ear clean')
group by 1,2 order by n desc limit 120
;;
--print billed clinics (short) and units since Apr
select billed_clinic_short, clinic_unit, count(distinct client_phone) phones, min(sale_date), max(sale_date)
from vetbuddy.sales where sale_date >= date '2025-12-01' group by 1,2 order by 3 desc
;;
--print species
select species, count(distinct client_phone) from vetbuddy.sales where sale_date >= date '2025-12-15' group by 1 order by 2 desc limit 15
