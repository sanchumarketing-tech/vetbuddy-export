--print Runo outgoing calls, last 7 days: caller name matched to a unit (no names printed for unmatched callers)
with c as (select agent, count(*) n, count(*) filter (where answered) a from calldesk.calls where source = 'Runo' and direction = 'out' and call_at >= now() - interval '8 days' group by agent)
select case when agent ~* 'adyar|palavakkam' then 'ADYAR' when agent ~* 'anna ?nagar' then 'ANNA NAGAR' when agent ~* 'velachery' then 'VELACHERY'
            when agent ~* 'neelangarai' then 'NEELANGARAI' when agent ~* 'valasaravakkam|vadapalani' then 'VALASARAVAKKAM' when agent ~* 'madurai' then 'MADURAI'
            when agent ~* 'coimbatore|cbe|kovai' then 'COIMBATORE' when agent ~* 'wheel|vow' then 'VET ON WHEELS' else '(other)' end unit,
       count(*) callers, sum(n) calls, sum(a) answered, string_agg(case when agent ~* 'adyar|palavakkam|anna|velachery|neelangarai|valasaravakkam|madurai|coimbatore|cbe|wheel|vow|petstore|sanchu' then agent end, ' | ') matched_names
  from c group by 1 order by 1;;
--print direction and day spread
select call_at::date d, count(*) filter (where direction='out') out_calls, count(*) filter (where direction='in') in_calls, max(loaded_at) loaded from calldesk.calls where source='Runo' and call_at >= now() - interval '5 days' group by 1 order by 1
