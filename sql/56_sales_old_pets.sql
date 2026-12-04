-- =====================================================================
-- 56  Old VetBuddy history, compact (4 Dec 2026): one row per pet, 30 Jul 2019 - 19 Dec 2025
--   Filled by tools/old_pets_compact.py (workflow "Old VetBuddy pets (compact)"). Next to vetbuddy.sales_old_summary
--   (one row per phone). Only needed if the loader login may not create the table itself.
-- =====================================================================
create table if not exists vetbuddy.sales_old_pets (
  pet_key text primary key, phone text, client_name text, client_id text, pet_name text, species text, breed text,
  dob_text text, unit text, first_visit date, last_visit date, visit_days int, spend int, last_service text,
  vaccinations smallint, first_vaccination date, last_vaccination date, last_vaccine text, last_deworm date,
  baths smallint, last_bath date, haircuts smallint, last_haircut date, consultations smallint, last_consultation date,
  last_boarding date);
create index if not exists sales_old_pets_phone on vetbuddy.sales_old_pets (phone);
grant select, insert, update, delete, truncate on vetbuddy.sales_old_pets to vb_loader;
