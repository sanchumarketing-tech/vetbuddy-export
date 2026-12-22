--print VetBuddy items matched as tick prevention (last 12 months)
select item_name, count(*) n from vetbuddy.sales
where sale_date >= current_date - 365 and item_name ~* 'bravecto|nexgard|simparica|frontline|credelio|fluralaner|spot ?on|tick collar|seresto|fipronil'
group by 1 order by 2 desc limit 25
;;
--print VetBuddy items matched as tick (test / treatment)
select item_name, count(*) n from vetbuddy.sales
where sale_date >= current_date - 365 and item_name ~* 'tick|flea|ehrlichia|babesia|4dx|snap test' and item_name !~* 'bravecto|nexgard|simparica|frontline|credelio|fluralaner|spot ?on|tick collar|seresto|fipronil'
group by 1 order by 2 desc limit 25
;;
--print pharmacy (Gofrugal) tick prevention items, last 12 months
select column_name from information_schema.columns where table_schema='vetbuddy' and table_name='pharmacy_sales' order by ordinal_position
