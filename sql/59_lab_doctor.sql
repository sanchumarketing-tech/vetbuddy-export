-- =====================================================================
-- 59  Lab Desk: doctor of each abnormal report (4 Dec 2026)
--   For the pet (VetBuddy pet id) take the billing on or before the report date (up to 30 days back):
--     first a bill line whose item matches one of the report's tests, else the last bill with a doctor;
--   the doctor of that billing is shown before the unit. Filled automatically whenever the board is rebuilt
--   (trigger on lab.board), and filled now for the current board.
--   Run in pgAdmin on the Supabase database (F5).
-- =====================================================================
begin;
alter table lab.board add column if not exists doctor text;

create or replace function lab.find_doctor(p_phone text, p_pet text, p_date date, p_tests text) returns text
language sql stable security definer set search_path = lab, calldesk, public as $$
  select nullif(trim(s.doctor), '')
    from vetbuddy.sales s
   where calldesk.norm_phone(s.client_phone) = calldesk.norm_phone(p_phone)
     and s.sale_date between p_date - 30 and p_date
     and substring(s.client_id from '\(([^)]*)\)') = p_pet
     and nullif(trim(s.doctor), '') is not null
   order by (coalesce(p_tests, '') <> '' and (
               lower(p_tests) like '%' || lower(trim(s.item_name)) || '%'
               or exists (select 1 from regexp_split_to_table(lower(p_tests), '\s*,\s*') t
                           where length(t) >= 4 and lower(s.item_name) like '%' || t || '%'))) desc,
            s.sale_date desc, s.sale_datetime desc nulls last
   limit 1
$$;

create or replace function lab.board_doctor() returns trigger
language plpgsql security definer set search_path = lab, calldesk, public as $$
begin
  if new.doctor is null then
    new.doctor := lab.find_doctor(new.phone, new.pet_id, new.last_report, new.tests);
  end if;
  return new;
end $$;
drop trigger if exists board_doctor on lab.board;
create trigger board_doctor before insert on lab.board for each row execute function lab.board_doctor();

update lab.board b set doctor = lab.find_doctor(b.phone, b.pet_id, b.last_report, b.tests) where b.doctor is null;
select count(*) as reports, count(doctor) as with_doctor from lab.board;
commit;
