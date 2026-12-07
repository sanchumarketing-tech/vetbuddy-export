#!/usr/bin/env python3
"""One-off case check (5 Dec 2026): one customer, matched by an md5 of the phone - no phone in code or log."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
H = "7bc5fdbae3e257e1dd393d6289700b0c"
Q = [
 ("VetBuddy bills since 20 Nov", """select sale_date, sales_unit, plan_subcategory, left(item_name, 50), substring(client_id from '\\(([^)]*)\\)') pet_id, patient_name, doctor
   from vetbuddy.sales where md5(calldesk.norm_phone(client_phone)) = %(h)s and sale_date >= date '2026-11-20' order by sale_date, sale_datetime"""),
 ("Same pets billed under another phone since 20 Nov", """select s.sale_date, s.sales_unit, s.plan_subcategory, left(s.item_name, 40), s.patient_name, md5(calldesk.norm_phone(s.client_phone)) = %(h)s same_phone
   from vetbuddy.sales s where s.sale_date >= date '2026-11-20' and substring(s.client_id from '\\(([^)]*)\\)') in
     (select substring(client_id from '\\(([^)]*)\\)') from vetbuddy.sales where md5(calldesk.norm_phone(client_phone)) = %(h)s) order by 1"""),
 ("Appointments since 20 Nov", """select appt_date, appt_time, status, clinic, appt_type, pet from calldesk.appointments where md5(calldesk.norm_phone(phone)) = %(h)s and appt_date >= date '2026-11-20' order by 1"""),
 ("Latest VetBuddy bill date loaded", "select max(sale_date) from vetbuddy.sales"),
 ("Call Desk rows for this number", """select list_date, reasons->0->>'type', outcome, left(note, 40), called_at, (select count(*) from jsonb_array_elements(reasons)) from calldesk.queue where md5(phone) = %(h)s and list_date >= date '2026-11-20' order by 1"""),
 ("Follow-ups for this number", """select * from calldesk.followups where md5(phone) = %(h)s order by 1 desc limit 5"""),
 ("Latest appointment date loaded", "select max(appt_date), max(appt_date) filter (where appt_date <= calldesk.today()) from calldesk.appointments"),
]
con = vs.connect(); cur = con.cursor()
for t, q in Q:
    print("\n### " + t)
    try:
        cur.execute(q, {"h": H})
        for r in cur.fetchall(): print(" | ".join("" if v is None else str(v) for v in r))
    except Exception as e:
        con.rollback(); print("ERROR", str(e).split("\n")[0][:200])
