--print DND / deceased remarks of billed customers by source: numbers, not blocked yet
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
hit as materialized (select src, p, left(txt, 200) txt, case when txt ~* '\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out' then 'dnd' else 'deceased' end kind, count(*) n
          from x where length(txt) > 2 and txt ~* '\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out|\m(deceased|expired|expried|passed ?away|died|dead|demise|death|no more|euthan\w*)\M' and p ~ '^[6-9][0-9]{9}$' group by 1, 2, 3, 4),
bl as materialized (select right(regexp_replace(phone, '\D', '', 'g'), 10) p from calldesk.exclusions
       union select right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.queue where outcome = 'dnd'
       union select right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.deceased_map),
ph as materialized (select distinct right(regexp_replace(client_phone, '\D', '', 'g'), 10) p from vetbuddy.sales where client_phone is not null),
ok as (select h.*, (bl.p is not null) blocked from hit h join ph on ph.p = h.p left join bl on bl.p = h.p)
select src, kind, count(distinct p) numbers, count(distinct p) filter (where not blocked) not_blocked from ok group by 1, 2 order by 1, 2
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
hit as materialized (select src, p, left(txt, 200) txt, case when txt ~* '\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out' then 'dnd' else 'deceased' end kind, count(*) n
          from x where length(txt) > 2 and txt ~* '\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out|\m(deceased|expired|expried|passed ?away|died|dead|demise|death|no more|euthan\w*)\M' and p ~ '^[6-9][0-9]{9}$' group by 1, 2, 3, 4),
bl as materialized (select right(regexp_replace(phone, '\D', '', 'g'), 10) p from calldesk.exclusions
       union select right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.queue where outcome = 'dnd'
       union select right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.deceased_map),
ph as materialized (select distinct right(regexp_replace(client_phone, '\D', '', 'g'), 10) p from vetbuddy.sales where client_phone is not null),
ok as (select h.*, (bl.p is not null) blocked from hit h join ph on ph.p = h.p left join bl on bl.p = h.p)
select src, kind, p, txt, n from ok where not blocked
