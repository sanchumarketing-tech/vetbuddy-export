--print what completed appointments were billed for, by type
with a as (select appt_type, calldesk.norm_phone(phone) p, appt_date d from calldesk.appointments where status ~* 'check ?out|complete' and appt_date >= '2026-10-01' and appt_type in ('Weekend Camp','Wednesday Offer','Doctor On Wheels','Out Patient','Grooming','Walkin','Happy Hours','Vaccine Camp','Consultation & Saloon')),
s as (select calldesk.norm_phone(client_phone) p, sale_date d, bool_or(plan_category !~* 'spa|saloon|groom|boarding|hygiene|food|toys|other services') clin, bool_or(plan_category ~* 'spa|saloon|groom|boarding|hygiene|other services') non from vetbuddy.sales where sale_date >= '2026-10-01' group by 1,2)
select appt_type, count(*) n, count(s.p) billed, count(*) filter (where clin and not non) clinical_only, count(*) filter (where non and not clin) nonclinical_only, count(*) filter (where non and clin) both_kinds from a left join s using (p,d) group by 1 order by 2 desc
;;
--print no-shows this month still open, by type
with x as (select distinct on (p) * from (select calldesk.norm_phone(phone) p, appt_id, appt_date, appt_type from calldesk.appointments where appt_date >= date_trunc('month',current_date) and appt_date < current_date and status ~* 'no.?show') y where p ~ '^[6-9]\d{9}$' order by p, appt_date desc)
select appt_type, count(*) n from x where not exists (select 1 from calldesk.appointments b where calldesk.norm_phone(b.phone)=x.p and b.appt_id<>x.appt_id and b.appt_date>=x.appt_date and coalesce(b.status,'') !~* 'cancel|no.?show')
 and not exists (select 1 from vetbuddy.sales s where calldesk.norm_phone(s.client_phone)=x.p and s.sale_date>=x.appt_date) group by 1 order by 2 desc
;;
--print nobivac items: also a Vaccination line on the same day
with n as (select distinct client_id, sale_date from vetbuddy.sales where item_name ~* 'nobivac|anniversary anti-rabies' and sale_date > current_date-365)
select count(*) days, count(*) filter (where exists (select 1 from vetbuddy.sales s where s.client_id=n.client_id and s.sale_date=n.sale_date and s.item_name ~* '^Vaccination & Physical')) with_line from n
;;
--print reminders this month by purpose
select purpose, count(*) n from calldesk.reminders where due between date_trunc('month',current_date) and date_trunc('month',current_date)+interval '1 month -1 day' group by 1 order by 2 desc limit 25
;;
--print services sub items non clinical
select plan_category, plan_subcategory, count(*) n from vetbuddy.sales where plan_category in ('Services','Treatment 18%','OTHER SERVICES 18%','Customer Specific 0%') group by 1,2 order by 3 desc limit 25
