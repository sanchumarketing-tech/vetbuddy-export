--print churned numbers by last visit (no weekly limit), not blocked
with l as (select calldesk.norm_phone(client_phone) p, max(sale_date) d from vetbuddy.sales where client_id is not null group by 1),
b as (select phone from calldesk.exclusions where phone is not null union select phone from calldesk.deceased_map where all_dead)
select case when current_date-d>1095 then '5: 3+ years' when current_date-d>730 then '4: 2-3 years' when current_date-d>365 then '3: 1-2 years' when current_date-d>180 then '2: 180-365' when current_date-d>90 then '1: 90-180' when current_date-d>=60 then '0: 60-90' else 'active, under 60' end g, count(*) n
from l where p ~ '^[6-9]\d{9}$' and not exists (select 1 from b where b.phone=l.p) group by 1 order by 1
;;
--print churned 60 days to 1 year / all, by unit of last visit
with l as (select distinct on (calldesk.norm_phone(client_phone)) calldesk.norm_phone(client_phone) p, sale_date d, upper(trim(sales_unit)) u from vetbuddy.sales where client_id is not null order by calldesk.norm_phone(client_phone), sale_date desc),
b as (select phone from calldesk.exclusions where phone is not null union select phone from calldesk.deceased_map where all_dead)
select u, count(*) filter (where current_date-d between 60 and 365) to_1yr, count(*) filter (where current_date-d > 365) over_1yr from l where p ~ '^[6-9]\d{9}$' and current_date-d >= 60 and not exists (select 1 from b where b.phone=l.p) group by 1 order by 1
;;
--print birthdays this month by last visit
with p as (select distinct on (substring(client_id from '\(([^)]*)\)')) patient_dob_text t, sale_date d, calldesk.norm_phone(client_phone) ph, substring(client_id from '\(([^)]*)\)') pid from vetbuddy.sales where client_id is not null order by substring(client_id from '\(([^)]*)\)'), sale_date desc)
select case when current_date-d<=365 then 'seen in 1 year' when current_date-d<=730 then '1-2 years' else 'over 2 years' end g, count(distinct ph) numbers from p where t like to_char(current_date,'Mon')||'%' and not exists (select 1 from calldesk.deceased_pets x where x.pet_id=p.pid) group by 1
;;
--print runo outgoing calls per day, last 7 days
select call_at::date d, count(*) calls, count(distinct phone) numbers from calldesk.calls where source='Runo' and direction='out' and call_at > current_date-7 group by 1 order by 1
