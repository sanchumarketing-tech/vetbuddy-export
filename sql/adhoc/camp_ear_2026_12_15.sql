--print queue units
select unit, count(distinct phone) from calldesk.queue group by 1 order by 2 desc limit 30
;;
with base as (
  select right(regexp_replace(client_phone, '\D', '', 'g'), 10) as phone, client_name, patient_name, species, breed, sale_date, item_name,
         coalesce(clinic_unit, case
           when billed_clinic ilike '%koramangala%' or billed_clinic ilike '%whitefield%' or billed_clinic ilike '%bangalore%' then 'BLR'
           when billed_clinic ilike '%anna nagar%' then 'ANNA NAGAR' when billed_clinic ilike '%adyar%' then 'ADYAR'
           when billed_clinic ilike '%velachery%' then 'VELACHERY' when billed_clinic ilike '%neelangarai%' then 'NEELANGARAI'
           when billed_clinic ilike '%palavakkam%' then 'PALAVAKKAM' when billed_clinic ilike '%coimbatore%' or billed_clinic ilike '%saibaba%' then 'COIMBATORE'
           when billed_clinic ilike '%valasaravakkam%' then 'VALASARAVAKKAM' when billed_clinic ilike '%madurai%' then 'MADURAI' else 'OTHER' end) as unit,
         (item_name ~* '(^|[^a-z])ear (clean|mite|flush)|ear cleaning|ear mite|ear flushing|ear & eye|ear diagnostic|ear drps|epiotic') as is_ear
  from vetbuddy.sales
  where client_phone is not null and sale_date >= date '2019-01-01' and coalesce(is_vow, false) = false
),
ph as (
  select phone,
         max(sale_date) as last_visit,
         max(sale_date) filter (where is_ear) as last_ear,
         (array_agg(unit order by sale_date desc) filter (where unit <> 'OTHER'))[1] as new_unit,
         (array_agg(client_name order by sale_date desc))[1] as customer,
         bool_or(unit = 'BLR') as any_blr,
         string_agg(distinct patient_name, ', ') filter (where sale_date >= current_date - 730 and species in ('Canine','Feline','Dog','cat')) as pets,
         string_agg(distinct species, ', ') filter (where sale_date >= current_date - 730 and species in ('Canine','Feline','Dog','cat')) as species,
         string_agg(distinct breed, ', ') filter (where sale_date >= current_date - 730 and species in ('Canine','Feline','Dog','cat')) as breeds,
         bool_or(species in ('Canine','Dog') and breed ~* 'cocker|spaniel|labrador|lab|golden|beagle|shih|lhasa|basset|poodle|maltese|german shepherd|gsd|pug|retriever|dachshund|bloodhound|cavalier')
           filter (where sale_date >= current_date - 730) as ear_breed,
         bool_or(species in ('Canine','Feline','Dog','cat')) filter (where sale_date >= current_date - 365) as pet_12m
  from base where phone ~ '^[6-9][0-9]{9}$'
  group by phone
),
ph2 as (
  select ph.*, coalesce(ph.new_unit, upper(q.unit), case
           when o.last_unit ilike '%koramangala%' or o.last_unit ilike '%whitefield%' then 'BLR'
           when o.last_unit ilike '%anna%' then 'ANNA NAGAR' when o.last_unit ilike '%adyar%' then 'ADYAR'
           when o.last_unit ilike '%velachery%' then 'VELACHERY' when o.last_unit ilike '%neelangarai%' then 'NEELANGARAI'
           when o.last_unit ilike '%palavakkam%' then 'PALAVAKKAM' when o.last_unit ilike '%coimbatore%' or o.last_unit ilike '%saibaba%' or o.last_unit ilike '%cbe%' then 'COIMBATORE'
           else upper(o.last_unit) end) as last_unit,
         coalesce(o.last_unit ilike '%koramangala%' or o.last_unit ilike '%whitefield%', false) as old_blr
  from ph left join vetbuddy.sales_old_summary o on o.phone = ph.phone
          left join lateral (select unit from calldesk.queue qq where qq.phone = ph.phone and qq.unit is not null order by list_date desc limit 1) q on true
),
t as (
  select *, case
    when last_ear between current_date - 120 and current_date - 30 then 1
    when last_ear between current_date - 730 and current_date - 121 then 2
    when ear_breed and last_visit >= current_date - 730 then 3
    when pet_12m then 4
    when last_visit >= current_date - 1095 then 5 else 6 end as tier
  from ph2
  where last_unit in ('ADYAR','NEELANGARAI','PALAVAKKAM','ANNA NAGAR','VELACHERY','COIMBATORE')
    and not any_blr and not old_blr
    and (last_ear is null or last_ear < current_date - 30)
    and not calldesk.is_blocked(phone)
)
select initcap(last_unit) as unit, phone, customer, pets, species, breeds, tier,
       case tier when 1 then 'DS08: ear cleaning / ear-mite / medicated ear billed 30-120 days ago, no ear visit since'
                 when 2 then 'Ear service billed 4-24 months ago, none since'
                 when 3 then 'Ear-prone dog breed (spaniel, lab, golden, beagle, shih tzu, lhasa...) visited in last 2 years'
                 when 4 then 'Dog/cat visited in last 12 months'
                 when 5 then 'Lapsed: last visit 1-3 years ago' else 'Lapsed: last visit 3+ years ago' end as logic,
       last_ear, last_visit
from t where tier is not null
order by tier, last_visit desc
