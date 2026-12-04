-- =====================================================================
-- 61  Lab Desk: invoice number of the matching test bill (4 Dec 2026)
--   The same bill line that gives the doctor (Services and Goods matches a test of the report, same pet, on or up
--   to 30 days before the report date) - its invoice number is shown next to the doctor. Blank when no match.
--   Run in pgAdmin on the Supabase database (F5).
-- =====================================================================
begin;
alter table lab.board add column if not exists invoice_no text;
create or replace function lab.find_invoice(p_phone text, p_pet text, p_date date, p_tests text) returns text
language sql stable security definer set search_path = lab, calldesk, public as $$
  -- 4 Dec 2026: invoice of the same matching bill line as lab.find_doctor - only a bill line whose Services and Goods matches one of the report's tests (same pet, on or up to
  --   30 days before the report date); no match = no doctor (never just the pet's previous bill)
  select nullif(trim(s.invoice_no), '')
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
  if new.invoice_no is null then
    new.invoice_no := lab.find_invoice(new.phone, new.pet_id, new.last_report, new.tests);
  end if;
  return new;
end $$;

update lab.board b set invoice_no = lab.find_invoice(b.phone, b.pet_id, b.last_report, b.tests);
select count(*) as reports, count(doctor) as with_doctor, count(invoice_no) as with_invoice from lab.board;
commit;
