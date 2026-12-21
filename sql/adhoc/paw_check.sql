--print birth months of pets seen in the last year
with p as (select distinct on (substring(client_id from '\(([^)]*)\)')) patient_dob_text t from vetbuddy.sales where sale_date > current_date - 365 and patient_dob_text ~ '^[A-Z][a-z]{2}, \d{2} \d{4}$' order by substring(client_id from '\(([^)]*)\)'), sale_date desc)
select left(t,3) m, count(*) n, count(*) filter (where substring(t from 6 for 2)='01') day_1 from p group by 1 order by 2 desc
;;
--print december days
with p as (select distinct on (substring(client_id from '\(([^)]*)\)')) patient_dob_text t from vetbuddy.sales where sale_date > current_date - 365 and patient_dob_text ~ '^[A-Z][a-z]{2}, \d{2} \d{4}$' order by substring(client_id from '\(([^)]*)\)'), sale_date desc)
select substring(t from 6 for 2) d, count(*) n from p where t like 'Dec%' group by 1 order by 1
