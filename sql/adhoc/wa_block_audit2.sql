--print text columns that can hold a DND / deceased remark
select table_schema || '.' || table_name t, string_agg(column_name, ', ' order by ordinal_position) cols
from information_schema.columns
where table_schema in ('calldesk', 'vetbuddy', 'lab', 'paw', 'bot') and data_type in ('text', 'character varying')
  and column_name ~* 'status|reason|note|remark|outcome|dispos|comment|tag|stage|purpose|feedback|label'
group by 1 order by 1
;;
--print phone columns
select table_schema || '.' || table_name t, string_agg(column_name, ', ' order by ordinal_position) cols
from information_schema.columns
where table_schema in ('calldesk', 'vetbuddy', 'lab', 'paw', 'bot') and column_name ~* 'phone|mobile|number|contact'
group by 1 order by 1
