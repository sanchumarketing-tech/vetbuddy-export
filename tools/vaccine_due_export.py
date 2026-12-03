#!/usr/bin/env python3
"""
One-off (3 Dec 2026): vaccine-due leads from the Call Desk, up to PER_UNIT (100) per active unit, as an Excel file.
Leads = the Call Desk candidate step (temporary copy of build_list, nothing written) as of today and today + 14,
vaccine reasons only (vaccine_due / vaccine_course / rabies_course), one row per number; numbers already booked / DND / deceased / wrong number, DND and deceased lists are left out.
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
DAYS = [0, 14]   # candidates as of today and as of 2 weeks ahead: due from 30 days ago to ~3 weeks ahead
TYPES = ("vaccine_due", "vaccine_course", "rabies_course")


def candidates(cur):
    """Run the Call Desk's own candidate step (a temporary copy of calldesk.build_list that stops before it writes anything)."""
    cur.execute("select current_user, (select pg_get_userbyid(proowner) from pg_proc where oid = 'calldesk.build_list(date,boolean)'::regprocedure), "
                "(select pg_get_userbyid(relowner) from pg_class where oid = 'vetbuddy.mv_pbi_pet'::regclass)")
    me, fowner, mowner = cur.fetchone()
    print("DB user:", me, "| build_list owner:", fowner, "| mv owner:", mowner)
    if me != fowner:
        try:
            cur.execute("savepoint r"); cur.execute(f'set local role "{fowner}"'); print("Running as", fowner)
        except Exception as e:  # noqa: BLE001
            cur.execute("rollback to savepoint r"); print("Could not switch role:", type(e).__name__)
    cur.execute("select pg_get_functiondef('calldesk.build_list(date,boolean)'::regprocedure)")
    src = cur.fetchone()[0]
    a = src.index("  perform calldesk.refresh_status(d - 14);")
    b = src.index("  end if;", a) + len("  end if;")
    src = src[:a] + src[b:]                                   # no status refresh, no "already built" check, no deletes
    w = src.index("  insert into calldesk.followups")
    src = src[:w] + "  return null;\n" + src[w:]              # stop before the first write
    src = src.replace("FUNCTION calldesk.build_list(", "FUNCTION pg_temp.vcands(", 1)
    cur.execute(src)
    cur.execute("create temp table v_out (phone text, client text, unit text, pet text, type text, label text, due date, as_of date)")
    for k in DAYS:
        cur.execute("select pg_temp.vcands(current_date + %s, false)", (k,))
        cur.execute("insert into v_out select phone, client, upper(trim(unit)), pet, type, label, due, current_date + %s from t_cand "
                    "where type = any(%s)", (k, list(TYPES)))
        cur.execute("select string_agg(format('drop table if exists %I', relname), '; ') from pg_class "
                    "where relpersistence = 't' and relname like 't\\_%' and relkind = 'r'")
        q = cur.fetchone()[0]
        if q:
            cur.execute(q)


SQL = """
with latest as (select distinct on (right(regexp_replace(phone, '\\D', '', 'g'), 10)) right(regexp_replace(phone, '\\D', '', 'g'), 10) p, *
                from v_out order by right(regexp_replace(phone, '\\D', '', 'g'), 10), as_of, due),
bad as (select right(regexp_replace(phone, '\\D', '', 'g'), 10) p from calldesk.queue
          where list_date >= current_date - 30 and outcome in ('booked', 'dnd', 'deceased', 'wrong_number')
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.exclusions where reason = 'dnd'
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_map where all_dead
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_marked where phone is not null),
act as (select upper(trim(sales_unit)) u from vetbuddy.sales where sale_date >= current_date - 30 and coalesce(sales_unit, '') <> '' group by 1),
lastq as (select distinct on (right(regexp_replace(phone, '\\D', '', 'g'), 10)) right(regexp_replace(phone, '\\D', '', 'g'), 10) p,
                 list_date, outcome, connected_at from calldesk.queue where list_date >= current_date - 30
          order by right(regexp_replace(phone, '\\D', '', 'g'), 10), list_date desc),
ok as (select l.*, q.list_date ql, q.outcome qo, q.connected_at qc,
              row_number() over (partition by l.unit order by abs(l.due - current_date), l.due) rn
       from latest l join act on act.u = l.unit left join lastq q on q.p = l.p
       where l.p ~ '^[6-9][0-9]{9}$' and l.p not in (select p from bad where p is not null))
select unit, p, client, pet, label, due, ql, qo, qc is not null from ok where rn <= %s order by unit, rn
"""

def main():
    con = vs.connect(); cur = con.cursor()
    candidates(cur)
    cur.execute(SQL, (PER,)); rows = cur.fetchall(); con.rollback(); con.close()
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Vaccine due leads"
    ws.append(["S.No", "Unit", "Phone", "Client", "Pet", "Vaccine due (Call Desk reason)", "Due date", "Last on Call Desk list",
               "Last outcome", "Answered on Call Desk"])
    per = {}
    for i, (u, p, c, pet, lab, due, ld, oc, ans) in enumerate(rows, 1):
        per[u] = per.get(u, 0) + 1
        ws.append([i, u.title(), p, c, pet, lab, due, ld, oc or "", "Yes" if ans else "No"])
    for col in ("G", "H"):
        for cell in ws[col][1:]:
            cell.number_format = "dd-mm-yyyy"
    for k, w in enumerate([7, 22, 13, 26, 16, 80, 12, 14, 14, 12], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(k)].width = w
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF"); cell.fill = PatternFill("solid", fgColor="1F4E78")
    ws.freeze_panes = "D2"; ws.auto_filter.ref = ws.dimensions
    sm = wb.create_sheet("Summary"); sm.append(["Unit", "Leads in file"])
    for u, n in per.items():
        sm.append([u.title(), n])
    sm.append(["Total", len(rows)]); sm.append([])
    for t in ["Leads: the Call Desk's own vaccine rules (VetBuddy reminders, the vaccine chart, anti-rabies course), due from 30 days ago to 3 weeks ahead.",
              "Removed: booked / DND / deceased / wrong number on the Call Desk (30 days), the DND list and the deceased-pet list. One row per number.",
              f"Up to {PER} per active unit (VetBuddy bills in the last 30 days), nearest due date first.",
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
