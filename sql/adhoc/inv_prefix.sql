--print new rows: invoice prefix vs unit
select regexp_replace(invoice_no, '[0-9].*$', '') pfx, clinic_unit, count(distinct invoice_no) from vetbuddy.sales where sale_date >= date '2026-06-01' group by 1,2 order by 3 desc limit 30
;;
--print old rows: invoice prefixes
select regexp_replace(invoice_no, '[0-9].*$', '') pfx, count(distinct invoice_no), min(sale_date), max(sale_date) from vetbuddy.sales where sale_date < date '2025-12-20' group by 1 order by 2 desc limit 30
;;
--print sample old invoice numbers
select invoice_no from vetbuddy.sales where sale_date between date '2024-06-01' and date '2024-06-02' group by 1 limit 15
;;
--print queue columns
select column_name from information_schema.columns where table_schema='calldesk' and table_name='queue'
