#!/usr/bin/env python3
"""
One-off (3 Dec 2026): vaccine-due leads from the Call Desk, up to PER_UNIT (100) per active unit, as an Excel file.
Leads = Call Desk list rows (last 30 days) with a vaccine reason (vaccine_due / vaccine_course / rabies_course),
latest row per number; numbers already booked / DND / deceased / wrong number, DND and deceased lists are left out.
The file is encrypted (random AES-256 key, itself encrypted with tools/export_pub.pem; only the matching private key,
which is not in the repo, can open it). The log prints counts only (public repo).
"""
import os, subprocess, sys
from datetime import date
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402

PER = int(os.environ.get("PER_UNIT", "100"))
SQL = """
with r as (
  select q.list_date, q.phone, q.client, upper(trim(q.unit)) unit, q.outcome, q.called_at, q.connected_at, q.call_count,
         e->>'type' typ, e->>'label' label, e->>'pet' pet, nullif(e->>'due', '')::date due
  from calldesk.queue q, jsonb_array_elements(q.reasons) e
  where q.list_date >= current_date - 30 and e->>'type' in ('vaccine_due', 'vaccine_course', 'rabies_course')),
latest as (select distinct on (right(regexp_replace(phone, '\\D', '', 'g'), 10)) right(regexp_replace(phone, '\\D', '', 'g'), 10) p, *
           from r order by right(regexp_replace(phone, '\\D', '', 'g'), 10), list_date desc, due nulls last),
bad as (select right(regexp_replace(phone, '\\D', '', 'g'), 10) p from calldesk.queue
          where list_date >= current_date - 30 and outcome in ('booked', 'dnd', 'deceased', 'wrong_number')
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.exclusions where reason = 'dnd'
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_map where all_dead
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_marked where phone is not null),
act as (select upper(trim(sales_unit)) u from vetbuddy.sales where sale_date >= current_date - 30 and coalesce(sales_unit, '') <> '' group by 1),
ok as (select l.*, row_number() over (partition by l.unit order by (l.connected_at is not null), abs(coalesce(l.due, l.list_date) - current_date), l.list_date desc) rn
       from latest l join act on act.u = l.unit where l.p ~ '^[6-9][0-9]{9}$' and l.p not in (select p from bad where p is not null))
select unit, p, client, pet, label, due, list_date, outcome, call_count, connected_at is not null from ok where rn <= %s order by unit, rn
"""

def main():
    con = vs.connect(); cur = con.cursor()
    cur.execute(SQL, (PER,)); rows = cur.fetchall(); con.close()
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Vaccine due leads"
    ws.append(["S.No", "Unit", "Phone", "Client", "Pet", "Vaccine due (Call Desk reason)", "Due date", "Last on Call Desk list",
               "Last outcome", "Calls so far", "Answered before"])
    per = {}
    for i, (u, p, c, pet, lab, due, ld, oc, cc, ans) in enumerate(rows, 1):
        per[u] = per.get(u, 0) + 1
        ws.append([i, u.title(), p, c, pet, lab, due, ld, oc or "", cc, "Yes" if ans else "No"])
    for col in ("G", "H"):
        for cell in ws[col][1:]:
            cell.number_format = "dd-mm-yyyy"
    for k, w in enumerate([7, 22, 13, 26, 16, 70, 12, 14, 14, 10, 12], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(k)].width = w
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF"); cell.fill = PatternFill("solid", fgColor="1F4E78")
    ws.freeze_panes = "D2"; ws.auto_filter.ref = ws.dimensions
    sm = wb.create_sheet("Summary"); sm.append(["Unit", "Leads in file"])
    for u, n in per.items():
        sm.append([u.title(), n])
    sm.append(["Total", len(rows)]); sm.append([])
    for t in ["Leads: Call Desk list rows of the last 30 days with a vaccine reason (vaccine due / next vaccine in the course / rabies course).",
              "One row per phone number (latest list). Removed: booked, DND, deceased, wrong number, DND list, deceased-pet list.",
              f"Up to {PER} per active unit (VetBuddy bills in the last 30 days); not yet answered first, then nearest due date.",
              f"Made {date.today():%d-%m-%Y}."]:
        sm.append([t])
    sm.column_dimensions["A"].width = 40
    out = Path(os.environ.get("OUTPUT_DIR", "/tmp/vx")); out.mkdir(parents=True, exist_ok=True)
    f = out / f"Vaccine_Due_Leads_{date.today():%Y-%m-%d}.xlsx"; wb.save(f)
    print("Rows:", len(rows), "| per unit:", " | ".join(f"{u.title()} {n}" for u, n in per.items()))
    key = out / "k.bin"
    key.write_bytes(os.urandom(32))
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep",
                    "-in", str(key), "-out", str(out / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(f), "-out", str(out / "export.bin"),
                    "-pass", f"file:{key}"], check=True)
    key.unlink()
    f.unlink()

if __name__ == "__main__":
    main()
