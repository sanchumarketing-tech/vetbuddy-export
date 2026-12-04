-- =====================================================================
-- 57  DND and deceased numbers can never reach a Call Desk list (4 Dec 2026)
--   A guard on the database itself: whatever adds a row (daily build, top-up, call-back, follow-up, manual push),
--   a number that is
--     * on the exclusion list (DND, deceased, wrong number, other), or
--     * marked DND by an agent on any day, or
--     * a number whose pets are ALL deceased (VetBuddy deceased list)
--   is silently left out. Numbers with at least one living pet still come (only the deceased pet's reasons are dropped,
--   as before). Also removes such numbers from today's untouched rows and from the follow-up list now.
--   Sales data is NOT deleted (the calculations stay complete).  Undo: drop the two triggers (see the end).
--   Run in pgAdmin on the Supabase database (F5).
-- =====================================================================
begin;
set local statement_timeout = '5min';

create or replace function calldesk.is_blocked(p text) returns boolean
language sql stable security definer set search_path = calldesk, public as $$
  select p is not null and (
       exists (select 1 from calldesk.exclusions x where x.phone = p)
    or exists (select 1 from calldesk.queue q where q.phone = p and q.outcome = 'dnd')
    or exists (select 1 from calldesk.deceased_map m where m.phone = p and m.all_dead))
$$;

create or replace function calldesk.block_guard() returns trigger
language plpgsql security definer set search_path = calldesk, public as $$
begin
  if calldesk.is_blocked(new.phone) then
    return null;          -- the row is not added
  end if;
  return new;
end $$;

drop trigger if exists queue_block_guard on calldesk.queue;
create trigger queue_block_guard before insert on calldesk.queue
  for each row execute function calldesk.block_guard();
drop trigger if exists followups_block_guard on calldesk.followups;
create trigger followups_block_guard before insert on calldesk.followups
  for each row execute function calldesk.block_guard();

-- clean now: today's (and future) rows nobody has touched, and the follow-up list
with d as (
  delete from calldesk.queue q
   where q.list_date >= calldesk.today()
     and q.dialed_at is null and q.called_at is null and q.outcome is null and q.note is null
     and calldesk.is_blocked(q.phone)
  returning 1)
select count(*) as removed_from_todays_lists from d;
with d as (delete from calldesk.followups f where calldesk.is_blocked(f.phone) returning 1)
select count(*) as removed_from_followups from d;
commit;

-- Undo (only if ever needed):
--   drop trigger queue_block_guard on calldesk.queue; drop trigger followups_block_guard on calldesk.followups;
