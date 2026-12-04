-- =====================================================================
-- 60  Lab Desk: phone / client name from the whole VetBuddy history (4 Dec 2026)
--   The board takes the phone and client name from VetBuddy bills since the start date (1 Nov). A pet whose
--   owner has no bill since then showed "no phone". Now, when a board row has no phone, it is filled from the
--   pet's latest VetBuddy bill of any date (data since 2019). Done by the same trigger as the doctor (sql/59).
--   Doctor (changed 4 Dec): only from a bill line whose Services and Goods matches a test of the report - else blank.
--   Run in pgAdmin on the Supabase database (F5).
-- =====================================================================
begin;
create or replace function lab.find_doctor(p_phone text, p_pet text, p_date date, p_tests text) returns text
language sql stable security definer set search_path = lab, calldesk, public as $$
  -- 4 Dec 2026: only a bill line whose Services and Goods matches one of the report's tests (same pet, on or up to
  --   30 days before the report date); no match = no doctor (never just the pet's previous bill)
  select nullif(trim(s.doctor), '')
    from vetbuddy.sales s
   where substring(s.client_id from '\(([^)]*)\)') = p_pet
     and s.sale_date between p_date - 30 and p_date
     and nullif(trim(s.doctor), '') is not null
     and coalesce(p_tests, '') <> '' and length(trim(s.item_name)) >= 3
     and (lower(p_tests) like '%' || lower(trim(s.item_name)) || '%'
          or exists (select 1 from regexp_split_to_table(lower(p_tests), '\s*,\s*') t
                      where length(trim(t)) >= 4 and lower(s.item_name) like '%' || trim(t) || '%'))
   order by s.sale_date desc, s.sale_datetime desc nulls last
   limit 1
$$;
create or replace function lab.board_doctor() returns trigger
language plpgsql security definer set search_path = lab, calldesk, public as $$
declare r record;
begin
  if coalesce(new.phone, '') = '' or coalesce(new.client_name, '') = '' then
    select calldesk.norm_phone(s.client_phone) phone, s.client_name into r
      from vetbuddy.sales s
     where substring(s.client_id from '\(([^)]*)\)') = new.pet_id
       and (new.client_id is null or s.client_id like new.client_id || ' %' or s.client_id like '%(' || new.pet_id || ')')
       and coalesce(s.client_phone, '') <> ''
     order by s.sale_date desc limit 1;
    if found then
      new.phone := coalesce(nullif(new.phone, ''), r.phone);
      new.client_name := coalesce(nullif(new.client_name, ''), r.client_name);
    end if;
  end if;
  if new.doctor is null then
    new.doctor := lab.find_doctor(new.phone, new.pet_id, new.last_report, new.tests);
  end if;
  return new;
end $$;
-- fill the current board now
update lab.board b
   set phone = (select calldesk.norm_phone(s.client_phone) from vetbuddy.sales s
                 where substring(s.client_id from '\(([^)]*)\)') = b.pet_id and coalesce(s.client_phone, '') <> ''
                 order by s.sale_date desc limit 1),
       client_name = coalesce(nullif(b.client_name, ''), (select s.client_name from vetbuddy.sales s
                 where substring(s.client_id from '\(([^)]*)\)') = b.pet_id and coalesce(s.client_phone, '') <> ''
                 order by s.sale_date desc limit 1))
 where coalesce(b.phone, '') = '';
update lab.board b set doctor = lab.find_doctor(b.phone, b.pet_id, b.last_report, b.tests);   -- all rows again with the strict rule
select count(*) as reports, count(*) filter (where coalesce(phone, '') = '') as without_phone, count(doctor) as with_doctor from lab.board;
commit;
