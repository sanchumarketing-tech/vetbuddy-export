-- 64  Backend MIS (Corefactor) for the Google Sheet "Backend MIS Report"  (7 Dec 2026)
-- Run once in pgAdmin (Sanchu VetBuddy connection) as the admin user. Safe to run again.
-- It adds:
--   calldesk.mis_keys            one secret key per sheet (the sheet sends it; nothing else can read the data)
--   public.backend_mis(key, from, to)   Corefactor calls of those days, ready for the sheet:
--       agg     per date x hour x agent: inbound / missed (busy vs actual) / callback slabs / outbound / talk / visited / revenue
--       missed  every missed inbound call with its callback status (the "Not Connected List")
--       visits  every connected call that was followed by a VetBuddy bill within 7 days (the "Visited List")
-- Rules
--   Busy missed   = Corefactor status "Unreachable (Agent)": no backend agent was free / reachable when the call came.
--   Actual missed = "Unanswered (Agent)": the call rang an agent and was not picked up.
--   Callback      = the first ANSWERED call with that customer after the miss (our call back, or the customer calling
--                   again and getting answered; Corefactor or Runo), up to the end of the next day:
--                   within 5 min / within 1 hour / same day / next day; no answered call -> "Not Answered (Callback Tried)"
--                   if we dialled them, else "Not Called".
--   Visited       = a VetBuddy bill for that phone within 7 days after a connected backend (Corefactor) call.
--                   The visit is credited to the LAST connected backend call before the bill (one credit per visit day),
--                   so two agents never both get the same visit. Revenue = Net Sales - Net Return of those visit days.
-- The last statement shows the key: copy it into the sheet (menu Backend MIS > Set MIS key).

create table if not exists calldesk.mis_keys (key text primary key, note text not null, created_at timestamptz not null default now());
alter table calldesk.mis_keys enable row level security;
revoke all on calldesk.mis_keys from public, anon, authenticated;
insert into calldesk.mis_keys (key, note)
select replace(gen_random_uuid()::text, '-', ''), 'Backend MIS sheet'
 where not exists (select 1 from calldesk.mis_keys where note = 'Backend MIS sheet');

create or replace function public.backend_mis(p_key text, p_from date, p_to date) returns jsonb
language plpgsql stable security definer
set search_path = calldesk, public
set statement_timeout = '170s' as $f$
declare res jsonb;
begin
  if p_key is null or not exists (select 1 from calldesk.mis_keys where key = p_key) then
    raise exception 'Wrong MIS key' using errcode = '42501';
  end if;
  if p_from is null or p_to is null or p_to < p_from or p_to - p_from > 40 then
    raise exception 'Date range must be 1 to 41 days';
  end if;

  with k as (
    select c.call_key, c.call_at, c.call_at::date d, extract(hour from c.call_at)::int h,
           case when coalesce(nullif(trim(c.agent), ''), 'UNKNOWN') = 'UNKNOWN'
                     and c.direction = 'in' and not c.answered then 'No agent free'
                else coalesce(nullif(trim(c.agent), ''), 'UNKNOWN') end agent,
           coalesce(c.direction, '?') dir, c.answered ans, coalesce(c.status, '') status,
           coalesce(c.talk_s, c.duration_s, 0) talk, c.phone, coalesce(c.customer_name, '') cname
      from calldesk.calls c
     where c.source = 'Corefactor' and c.call_at >= p_from and c.call_at < p_to + 1
  ),
  m0 as (
    select k.call_key, k.call_at, k.d, k.phone,
           case when k.status ilike 'unreachable%' then 'B' else 'A' end mt, x.again_at, x.cb_at, x.try_at
      from k
      cross join lateral (
        select min(c2.call_at) filter (where c2.answered and c2.direction = 'in')  again_at,
               min(c2.call_at) filter (where c2.answered and c2.direction = 'out') cb_at,
               min(c2.call_at) filter (where c2.direction = 'out')                 try_at
          from calldesk.calls c2
         where c2.phone = k.phone and c2.call_at > k.call_at and c2.call_at < k.d + 2) x
     where k.dir = 'in' and not k.ans
  ),
  m as (
    select m0.*, least(m0.again_at, m0.cb_at) conn_at, n.tries,
           case when least(m0.again_at, m0.cb_at) is null then case when m0.try_at is not null then 'NA' else 'NC' end
                when least(m0.again_at, m0.cb_at) - m0.call_at <= interval '5 minutes' then '5M'
                when least(m0.again_at, m0.cb_at) - m0.call_at <= interval '1 hour' then '1H'
                when least(m0.again_at, m0.cb_at)::date = m0.d then 'SD'
                else 'ND' end slab
      from m0
      cross join lateral (
        select count(*)::int tries from calldesk.calls c3
         where c3.phone = m0.phone and c3.direction = 'out' and c3.call_at > m0.call_at
           and c3.call_at <= coalesce(least(m0.again_at, m0.cb_at), m0.d + 2)) n
  ),
  ac as (select distinct phone from k where ans and phone ~ '^[6-9][0-9]{9}$'),
  v as (
    select calldesk.norm_phone(s.client_phone) phone, s.sale_date, min(s.sale_datetime) first_at,
           round(sum(coalesce(s.amount, 0)))::bigint amt,
           (array_agg(s.clinic_unit order by s.sale_datetime))[1] unit
      from vetbuddy.sales s
     where s.sale_date between p_from and p_to + 7
       and calldesk.norm_phone(s.client_phone) in (select phone from ac)
     group by 1, 2
  ),
  vc as (
    select v.phone, v.sale_date, v.unit, v.amt, lc.call_key
      from v
      cross join lateral (
        select c.call_key from calldesk.calls c
         where c.source = 'Corefactor' and c.answered and c.phone = v.phone
           and c.call_at >= v.sale_date - 7 and c.call_at <= v.first_at
         order by c.call_at desc limit 1) lc
  ),
  vk as (
    select call_key, min(sale_date) sale_date, (array_agg(unit order by sale_date))[1] unit, sum(amt)::bigint amt
      from vc group by call_key
  ),
  j as (
    select k.*, m.mt, m.slab, vk.call_key vkey, vk.amt vamt
      from k left join m on m.call_key = k.call_key left join vk on vk.call_key = k.call_key
  ),
  agg as (
    select d, h, agent,
      count(*) filter (where dir = 'in') in_calls,
      count(*) filter (where dir = 'in' and ans) in_ans,
      count(*) filter (where mt is not null) in_missed,
      count(*) filter (where mt = 'B') busy,
      count(*) filter (where mt = 'A') actual,
      count(*) filter (where mt = 'B' and slab = '5M') b5, count(*) filter (where mt = 'B' and slab = '1H') b1,
      count(*) filter (where mt = 'B' and slab = 'SD') bs, count(*) filter (where mt = 'B' and slab = 'ND') bn,
      count(*) filter (where mt = 'B' and slab = 'NC') bnc, count(*) filter (where mt = 'B' and slab = 'NA') bna,
      count(*) filter (where mt = 'A' and slab = '5M') a5, count(*) filter (where mt = 'A' and slab = '1H') a1,
      count(*) filter (where mt = 'A' and slab = 'SD') as_, count(*) filter (where mt = 'A' and slab = 'ND') an,
      count(*) filter (where mt = 'A' and slab = 'NC') anc, count(*) filter (where mt = 'A' and slab = 'NA') ana,
      coalesce(sum(talk) filter (where dir = 'in' and ans), 0) in_talk,
      count(vkey) filter (where dir = 'in') in_vis, coalesce(sum(vamt) filter (where dir = 'in'), 0) in_rev,
      count(*) filter (where dir = 'out') out_calls,
      count(*) filter (where dir = 'out' and ans) out_conn,
      coalesce(sum(talk) filter (where dir = 'out' and ans), 0) out_talk,
      count(vkey) filter (where dir = 'out') out_vis, coalesce(sum(vamt) filter (where dir = 'out'), 0) out_rev
    from j group by d, h, agent
  )
  select jsonb_build_object(
    'from', p_from, 'to', p_to,
    'max_at', (select to_char(max(call_at), 'YYYY-MM-DD HH24:MI:SS') from k),
    'agg', coalesce((select jsonb_agg(jsonb_build_array(to_char(d, 'YYYY-MM-DD'), h, agent, in_calls, in_ans, in_missed, busy, actual,
              b5, b1, bs, bn, bnc, bna, a5, a1, as_, an, anc, ana, in_talk, in_vis, in_rev, out_calls, out_conn, out_talk, out_vis, out_rev)
              order by d, h, agent) from agg), '[]'::jsonb),
    'missed', coalesce((select jsonb_agg(jsonb_build_array(k.call_key, to_char(k.d, 'YYYY-MM-DD'), to_char(k.call_at, 'YYYY-MM-DD HH24:MI:SS'),
              k.h, k.agent, k.phone, k.cname, m.mt, m.slab, m.tries,
              coalesce(to_char(m.try_at, 'YYYY-MM-DD HH24:MI:SS'), ''), coalesce(to_char(m.again_at, 'YYYY-MM-DD HH24:MI:SS'), ''),
              coalesce(to_char(m.cb_at, 'YYYY-MM-DD HH24:MI:SS'), ''), coalesce(to_char(m.conn_at, 'YYYY-MM-DD HH24:MI:SS'), ''))
              order by k.call_at) from m join k on k.call_key = m.call_key), '[]'::jsonb),
    'visits', coalesce((select jsonb_agg(jsonb_build_array(to_char(k.d, 'YYYY-MM-DD'), to_char(k.call_at, 'YYYY-MM-DD HH24:MI:SS'),
              k.agent, k.dir, k.phone, k.cname, to_char(vk.sale_date, 'YYYY-MM-DD'), coalesce(vk.unit, ''), vk.amt)
              order by k.call_at) from vk join k on k.call_key = vk.call_key), '[]'::jsonb)
  ) into res;
  return res;
end $f$;
revoke all on function public.backend_mis(text, date, date) from public;
grant execute on function public.backend_mis(text, date, date) to anon, authenticated;

-- COPY THIS KEY into the sheet (menu Backend MIS > 1. Set MIS key)
select key as "COPY THIS MIS KEY" from calldesk.mis_keys where note = 'Backend MIS sheet';
