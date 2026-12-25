--print DND / deceased remarks by source: numbers, billed customers, of them not blocked today
with x as (
  select 'calls: disposition/status' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(disposition,'')||' | '||coalesce(status,'') txt from calldesk.calls
  union all select 'calls: notes' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(notes,'') txt from calldesk.calls
  union all select 'queue: outcome' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(outcome,'') txt from calldesk.queue
  union all select 'queue: note' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(note,'')||' | '||coalesce(try_note,'') txt from calldesk.queue
  union all select 'leads: status' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(status,'')||' | '||coalesce(purpose,'') txt from calldesk.leads
  union all select 'appointments: cancel reason' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(cancel_reason,'')||' | '||coalesce(status,'') txt from calldesk.appointments
  union all select 'call_log: notes' src, right(regexp_replace(coalesce(phone_no::text, customer_number::text)::text, '\D', '', 'g'), 10) p, coalesce(notes,'') txt from vetbuddy.call_log
  union all select 'lab board: remarks' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(remarks,'') txt from lab.board
  union all select 'vacc notes' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(note,'') txt from calldesk.pet_vacc_notes
  union all select 'vow touch' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(status,'') txt from calldesk.vow_touch),
hit as (select src, p, txt, case when txt ~* '\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out' then 'dnd' when txt ~* '\m(deceased|expired|expried|passed ?away|died|dead|demise|death|no more|euthan\w*)\M' then 'deceased' end kind from x where txt ~* '\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out|\m(deceased|expired|expried|passed ?away|died|dead|demise|death|no more|euthan\w*)\M'),
ph as (select distinct right(regexp_replace(client_phone, '\D', '', 'g'), 10) p from vetbuddy.sales where client_phone is not null),
m as (select distinct right(regexp_replace(phone, '\D', '', 'g'), 10) p from calldesk.deceased_map),
ok as (select h.*, exists (select 1 from ph where ph.p = h.p) billed, calldesk.is_blocked(h.p) or exists (select 1 from m where m.p = h.p) blocked from hit h where h.p ~ '^[6-9][0-9]{9}$')
select src, kind, count(distinct p) numbers, count(distinct p) filter (where billed) billed, count(distinct p) filter (where billed and not blocked) not_blocked from ok group by 1, 2 order by 1, 2
;;
with x as (
  select 'calls: disposition/status' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(disposition,'')||' | '||coalesce(status,'') txt from calldesk.calls
  union all select 'calls: notes' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(notes,'') txt from calldesk.calls
  union all select 'queue: outcome' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(outcome,'') txt from calldesk.queue
  union all select 'queue: note' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(note,'')||' | '||coalesce(try_note,'') txt from calldesk.queue
  union all select 'leads: status' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(status,'')||' | '||coalesce(purpose,'') txt from calldesk.leads
  union all select 'appointments: cancel reason' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(cancel_reason,'')||' | '||coalesce(status,'') txt from calldesk.appointments
  union all select 'call_log: notes' src, right(regexp_replace(coalesce(phone_no::text, customer_number::text)::text, '\D', '', 'g'), 10) p, coalesce(notes,'') txt from vetbuddy.call_log
  union all select 'lab board: remarks' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(remarks,'') txt from lab.board
  union all select 'vacc notes' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(note,'') txt from calldesk.pet_vacc_notes
  union all select 'vow touch' src, right(regexp_replace(phone::text, '\D', '', 'g'), 10) p, coalesce(status,'') txt from calldesk.vow_touch),
hit as (select src, p, txt, case when txt ~* '\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out' then 'dnd' when txt ~* '\m(deceased|expired|expried|passed ?away|died|dead|demise|death|no more|euthan\w*)\M' then 'deceased' end kind from x where txt ~* '\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out|\m(deceased|expired|expried|passed ?away|died|dead|demise|death|no more|euthan\w*)\M'),
ph as (select distinct right(regexp_replace(client_phone, '\D', '', 'g'), 10) p from vetbuddy.sales where client_phone is not null),
m as (select distinct right(regexp_replace(phone, '\D', '', 'g'), 10) p from calldesk.deceased_map),
ok as (select h.*, exists (select 1 from ph where ph.p = h.p) billed, calldesk.is_blocked(h.p) or exists (select 1 from m where m.p = h.p) blocked from hit h where h.p ~ '^[6-9][0-9]{9}$')
select src, kind, p, left(txt, 200) txt, count(*) n from ok where billed and not blocked group by 1, 2, 3, 4
