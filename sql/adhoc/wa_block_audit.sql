--print block sources: distinct 10-digit numbers
with n as (
  select 'exclusions: ' || coalesce(reason, '?') src, right(regexp_replace(phone, '\D', '', 'g'), 10) p from calldesk.exclusions
  union all select 'call desk outcome dnd', right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.queue where outcome = 'dnd'
  union all select 'deceased_map: every pet deceased', right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.deceased_map where all_dead
  union all select 'deceased_map: some pets deceased', right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.deceased_map where not all_dead
  union all select 'deceased_marked by agents', right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.deceased_marked)
select src, count(distinct p) numbers from n where p ~ '^[6-9][0-9]{9}$' group by 1 order by 1
;;
--print exclusions stored in another format than 10 digits (is_blocked would miss them)
select count(*) all_rows, count(*) filter (where phone !~ '^[0-9]{10}$') other_format from calldesk.exclusions
;;
--print deceased pets: how many are linked to a phone
select count(*) pets, count(*) filter (where exists (select 1 from calldesk.deceased_map m where m.pet_id = d.pet_id)) linked,
       max(d.loaded_at)::date loaded, max(d.last_active) newest from calldesk.deceased_pets d
;;
--print bill lines without a pet id, by year (deceased cannot be matched by pet id there)
select extract(year from sale_date)::int y, count(*) lines, count(*) filter (where client_id is null or substring(client_id from '\(([^)]*)\)') is null) no_pet_id
from vetbuddy.sales group by 1 order by 1
;;
--print usable numbers under each rule
with s as (
  select distinct right(regexp_replace(client_phone, '\D', '', 'g'), 10) p, lower(trim(client_name)) c, lower(trim(patient_name)) n,
         substring(client_id from '\(([^)]*)\)') pid
  from vetbuddy.sales where client_phone is not null),
dp as (select pet_id, lower(trim(client_name)) c, lower(trim(pet_name)) n from calldesk.deceased_pets),
byid as (select distinct s.p from s join dp on dp.pet_id = s.pid),
byname as (select distinct s.p from s join dp on dp.c = s.c and dp.n = s.n and dp.n <> '' and dp.c <> ''),
map as (select distinct right(regexp_replace(phone, '\D', '', 'g'), 10) p from calldesk.deceased_map),
ph as (select distinct p from s where p ~ '^[6-9][0-9]{9}$'),
b as (select p, calldesk.is_blocked(p) blocked from ph)
select count(*) billed, count(*) filter (where blocked) blocked_now, count(*) filter (where not blocked) usable_now,
       count(*) filter (where not blocked and p in (select p from map)) more_some_pet_deceased,
       count(*) filter (where not blocked and p in (select p from byid)) more_by_pet_id,
       count(*) filter (where not blocked and p in (select p from byname)) more_by_owner_and_pet_name,
       count(*) filter (where not blocked and (p in (select p from map) or p in (select p from byid) or p in (select p from byname))) more_any
from b
