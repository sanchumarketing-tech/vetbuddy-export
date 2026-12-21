--print needed columns that are missing
select n.t, n.c from (values
 ('vetbuddy.sales','client_id,client_name,client_phone,invoice_no,item_name,plan_category,doctor,patient_name,species,breed,patient_dob_text,patient_gender,patient_weight_kg,sales_unit,amount,sale_date'),
 ('vetbuddy.sales_old_summary','phone,client_name,first_date,last_date,last_unit,last_pet,last_services,visit_days,spend'),
 ('vetbuddy.sales_old_pets','pet_key,phone'),
 ('calldesk.calls','source,direction,call_at,phone,answered,agent,line,notes,disposition,talk_s,duration_s,status'),
 ('calldesk.reminders','due,patient_id,purpose'),
 ('calldesk.appointments','appt_id,appt_date,appt_time,client,pet,phone,status,appt_type,clinic,cancel_reason'),
 ('calldesk.exclusions','phone'),('calldesk.queue','phone,outcome'),('calldesk.deceased_pets','pet_id'),('calldesk.deceased_map','phone,all_dead'),
 ('lab.board','vb_key,unit,phone,first_report'),('lab.done','vb_key,unit,phone,visit_date'),('lab.agents','id,name,role,units')) v(t,cs)
 cross join lateral (select v.t, unnest(string_to_array(v.cs,',')) c) n
 where not exists (select 1 from pg_attribute a where a.attrelid = to_regclass(n.t) and a.attname = n.c and not a.attisdropped)
;;
--print database size, bills
select pg_size_pretty(pg_database_size(current_database())) size, (select count(*) from vetbuddy.sales) bills, (select min(sale_date) from vetbuddy.sales) first_bill, (select max(sale_date) from vetbuddy.sales) last_bill, (select count(*) from vetbuddy.sales_old_summary) old_phones
;;
--print functions and indexes
select to_regprocedure('lab.me()') me, to_regprocedure('calldesk.norm_phone(text)') np, (select count(*) from pg_indexes where schemaname='vetbuddy' and indexdef ilike '%norm_phone%') sales_phone_ix, (select count(*) from pg_indexes where schemaname='calldesk' and tablename='appointments' and indexdef ilike '%norm_phone%') appt_ix
;;
--print appointment statuses, last 14 days
select status, count(*) n from calldesk.appointments where appt_date > current_date - 14 group by 1 order by 2 desc limit 20
;;
--print runo calls, last 7 days
select direction, count(*) n, max(call_at) last from calldesk.calls where source='Runo' and call_at > current_date - 7 group by 1
;;
--print dob formats
select regexp_replace(regexp_replace(patient_dob_text,'[A-Za-z]','a','g'),'[0-9]','9','g') f, count(*) n from vetbuddy.sales where sale_date > current_date - 60 group by 1 order by 2 desc limit 6
