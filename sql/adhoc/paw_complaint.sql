--print no-show appointments this month: type and complaint (counts only, common values)
select appt_type, left(coalesce(complaint, '(empty)'), 40) complaint, count(*) n from calldesk.appointments
 where appt_date >= '2026-12-01' and status ~* 'no.?show' group by 1, 2 having count(*) >= 3 order by n desc limit 40;;
--print share with a complaint
select count(*) all_noshow, count(*) filter (where nullif(trim(complaint), '') is not null) with_complaint from calldesk.appointments where appt_date >= '2026-12-01' and status ~* 'no.?show'
