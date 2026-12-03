#!/usr/bin/env python3
"""
One-off (3 Dec 2026): vaccine-due leads from the Call Desk, up to PER_UNIT (100) per active unit, as an Excel file.
Leads = the Call Desk candidate step (temporary copy of build_list, nothing written) as of today and today + 14,
vaccine reasons only (vaccine_due / vaccine_course / rabies_course), one row per number; numbers already booked / DND / deceased / wrong number, DND and deceased lists are left out.
The file is saved in SharePoint next to the Backend Call Log master; no artifact. The log prints counts only (public repo).
"""
import os, sys
from datetime import date
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402

PER = int(os.environ.get("PER_UNIT", "100"))
TYPES = ("vaccine_due", "vaccine_course", "rabies_course")


def candidates(cur):
    """Build tomorrow's Call Desk list inside this transaction (rolled back at the end - nothing is changed, like the
    dry-run job) and keep its vaccine candidates. Reads t_cand when allowed, else tomorrow's list rows + follow-ups."""
    cur.execute("set local statement_timeout = '15min'")
    cur.execute("create temp table v_out (phone text, client text, unit text, pet text, type text, label text, due date, as_of date)")
    cur.execute("select calldesk.build_list(current_date + 1, true)")
    print("Build (rolled back later):", str(cur.fetchone()[0])[:300])
    try:
        cur.execute("savepoint c")
        cur.execute("insert into v_out select phone, client, upper(trim(unit)), pet, type, label, due, current_date + 1 from t_cand "
                    "where type = any(%s)", (list(TYPES),))
        print("Vaccine candidates (all, before list limits):", cur.rowcount)
    except Exception as e:  # noqa: BLE001
        cur.execute("rollback to savepoint c")
        print("t_cand not readable (", type(e).__name__, ") - using the list rows")
        cur.execute("insert into v_out select q.phone, q.client, upper(trim(q.unit)), e->>'pet', e->>'type', e->>'label', "
                    "nullif(e->>'due', '')::date, q.list_date from calldesk.queue q, jsonb_array_elements(q.reasons) e "
                    "where q.list_date = current_date + 1 and e->>'type' = any(%s)", (list(TYPES),))
        print("Vaccine rows on tomorrow's list:", cur.rowcount)
    # + vaccine reasons on the Call Desk lists of the last 30 days (still not vaccinated since)
    cur.execute("insert into v_out select q.phone, q.client, upper(trim(q.unit)), e->>'pet', e->>'type', e->>'label', "
                "nullif(e->>'due', '')::date, q.list_date from calldesk.queue q, jsonb_array_elements(q.reasons) e "
                "where q.list_date between current_date - 90 and current_date and e->>'type' = any(%s)", (list(TYPES),))
    print("Vaccine rows on the lists of the last 90 days:", cur.rowcount)
    # + annual vaccine due from VetBuddy bills: last vaccination 11-15 months ago, none since (fills units up to the count)
    cur.execute("""insert into v_out
        select calldesk.norm_phone(v.client_phone), v.client_name, upper(trim(v.sales_unit)), v.patient_name, 'annual_due',
               'Annual vaccine due ' || to_char(v.last_vac + 365, 'DD Mon YYYY') || ' - last vaccination ' ||
               regexp_replace(v.item, '^Vaccination & Physical Examination\\s*-\\s*', '') || ' on ' || to_char(v.last_vac, 'DD Mon YYYY') ||
               ' (VetBuddy) - no vaccine since', v.last_vac + 365, current_date + 30
        from (select distinct on (substring(client_id from '\\(([^)]*)\\)')) client_phone, client_name, sales_unit, patient_name,
                     sale_date last_vac, item_name item
                from vetbuddy.sales where client_id is not null and item_name ilike 'Vaccination &%%'
               order by substring(client_id from '\\(([^)]*)\\)'), sale_date desc) v
        where v.last_vac between current_date - 365 - 120 and current_date - 365 + 21""")
    print("Annual vaccine due from VetBuddy (last vaccine 11-15 months ago):", cur.rowcount)
    # + vaccine course pending (3 Dec 2026, to reach 100 per unit): last vaccination was a primary / booster dose 25-300 days ago
    #   and nothing since - the next dose (or the annual) is overdue
    cur.execute("""insert into v_out
        select calldesk.norm_phone(v.client_phone), v.client_name, upper(trim(v.sales_unit)), v.patient_name, 'course_overdue',
               'Vaccine overdue - last dose ' || regexp_replace(v.item, '^Vaccination & Physical Examination\\s*-\\s*', '') ||
               ' on ' || to_char(v.last_vac, 'DD Mon YYYY') || ' (' || (current_date - v.last_vac) || ' days ago), no vaccine since (VetBuddy)',
               v.last_vac + 28, current_date + 60
        from (select distinct on (substring(client_id from '\\(([^)]*)\\)')) client_phone, client_name, sales_unit, patient_name,
                     sale_date last_vac, item_name item
                from vetbuddy.sales where client_id is not null and item_name ilike 'Vaccination &%%'
               order by substring(client_id from '\\(([^)]*)\\)'), sale_date desc) v
        where v.last_vac between current_date - 365 and current_date - 25 and v.item !~* 'annual|post ?bite'""")
    print("Vaccine course overdue from VetBuddy:", cur.rowcount)
    # last fill tier (units still short): any pet whose last vaccination was 9-24 months ago - due now or overdue
    cur.execute("""insert into v_out
        select calldesk.norm_phone(v.client_phone), v.client_name, upper(trim(v.sales_unit)), v.patient_name, 'vaccine_check',
               'Vaccination check - last vaccination ' || regexp_replace(v.item, '^Vaccination & Physical Examination\\s*-\\s*', '') ||
               ' on ' || to_char(v.last_vac, 'DD Mon YYYY') || ' (' || (current_date - v.last_vac) || ' days ago), no vaccine since (VetBuddy)',
               v.last_vac + 365, current_date + 90
        from (select distinct on (substring(client_id from '\\(([^)]*)\\)')) client_phone, client_name, sales_unit, patient_name,
                     sale_date last_vac, item_name item
                from vetbuddy.sales where client_id is not null and item_name ilike 'Vaccination &%%'
               order by substring(client_id from '\\(([^)]*)\\)'), sale_date desc) v
        where v.last_vac between current_date - 730 and current_date - 270 and v.item !~* 'post ?bite'""")
    print("Vaccination check (last vaccine 9-24 months ago):", cur.rowcount)
    # drop rows whose pet / number got a vaccination after the row was made
    cur.execute("""delete from v_out o where exists (select 1 from vetbuddy.sales s where calldesk.norm_phone(s.client_phone) = calldesk.norm_phone(o.phone)
                     and s.item_name ilike 'Vaccination &%%' and s.sale_date >= least(coalesce(o.due, o.as_of), o.as_of) - 7
                     and (o.pet is null or lower(s.patient_name) like lower(split_part(o.pet, ' ', 1)) || '%%'))""")
    print("Removed - vaccinated since:", cur.rowcount)


SQL = """
with latest as (select distinct on (right(regexp_replace(phone, '\\D', '', 'g'), 10)) right(regexp_replace(phone, '\\D', '', 'g'), 10) p, *
                from v_out order by right(regexp_replace(phone, '\\D', '', 'g'), 10), (case type when 'annual_due' then 1 when 'course_overdue' then 2 when 'vaccine_check' then 3 else 0 end), as_of desc, due),
bad as (select right(regexp_replace(phone, '\\D', '', 'g'), 10) p from calldesk.queue
          where list_date between current_date - 30 and current_date and outcome in ('booked', 'dnd', 'deceased', 'wrong_number')
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.exclusions where reason = 'dnd'
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_map where all_dead
        union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_marked where phone is not null),
act as (select upper(trim(sales_unit)) u from vetbuddy.sales where sale_date >= current_date - 30 and coalesce(sales_unit, '') <> '' group by 1),
lastq as (select distinct on (right(regexp_replace(phone, '\\D', '', 'g'), 10)) right(regexp_replace(phone, '\\D', '', 'g'), 10) p,
                 list_date, outcome, connected_at from calldesk.queue where list_date between current_date - 30 and current_date
          order by right(regexp_replace(phone, '\\D', '', 'g'), 10), list_date desc),
ok as (select l.*, q.list_date ql, q.outcome qo, q.connected_at qc,
              row_number() over (partition by l.unit order by (case l.type when 'annual_due' then 1 when 'course_overdue' then 2 when 'vaccine_check' then 3 else 0 end),
                                 abs(coalesce(l.due, current_date) - current_date), l.due) rn
       from latest l join act on act.u = l.unit left join lastq q on q.p = l.p
       where l.p ~ '^[6-9][0-9]{9}$' and l.p not in (select p from bad where p is not null))
select unit, p, client, pet, label, due, ql, qo, qc is not null from ok where rn <= %s order by unit, rn
"""

def sp_ctx():
    import vetbuddy_sales_export as vx
    from urllib.parse import quote
    import requests
    h = {"Authorization": f"Bearer {vx.graph_token()}"}
    master = os.environ.get("SP_CALLLOG_MASTER_PATH", "Sanchu Reports/Backend Call Log Report.xlsx").strip("/")
    drive = vx.sp_drive(h, os.environ.get("SP_CALLLOG_SITE_URL", ""), os.environ.get("SP_CALLLOG_LIBRARY", "Documents"))
    r = requests.get(f"{vx.GRAPH}/drives/{drive['id']}/root:/{quote(master)}", headers=h, timeout=60)
    vx._check(r, "Finding the call log master")
    return vx, h, r.json()["parentReference"]["driveId"], "/".join(master.split("/")[:-1]) or "Sanchu Reports"


def earlier_numbers():
    """Phone numbers of earlier vaccine-due sets (EXCLUDE_FILES, comma-separated names in the same SharePoint folder)."""
    names = [n.strip() for n in os.environ.get("EXCLUDE_FILES", "").split(",") if n.strip()]
    if not names:
        return set()
    from urllib.parse import quote
    import requests
    vx, h, drive_id, folder = sp_ctx()
    got = set()
    for n in names:
        r = requests.get(f"{vx.GRAPH}/drives/{drive_id}/root:/{quote(folder + '/' + n)}:/content", headers=h, timeout=120)
        if not r.ok:
            print("Earlier set not found:", n); continue
        tmp = Path("/tmp/prev.xlsx"); tmp.write_bytes(r.content)
        for row in openpyxl.load_workbook(tmp, read_only=True).worksheets[0].iter_rows(min_row=2, values_only=True):
            if row and len(row) > 2 and row[2]:
                got.add("".join(ch for ch in str(row[2]) if ch.isdigit())[-10:])
        tmp.unlink()
    return got


def main():
    con = vs.connect(); cur = con.cursor()
    candidates(cur)
    prev = earlier_numbers()
    if prev:
        cur.execute("create temp table v_prev (p text primary key)")
        cur.executemany("insert into v_prev values (%s) on conflict do nothing", [(x,) for x in prev])
        cur.execute("delete from v_out where right(regexp_replace(phone, '\\D', '', 'g'), 10) in (select p from v_prev)")
        print("Earlier sets:", len(prev), "numbers left out;", cur.rowcount, "candidate rows removed")
    cur.execute(SQL.replace("where rn <= %s order by unit, rn", "where true order by unit, rn").replace(
        "select unit, p, client, pet, label, due, ql, qo, qc is not null from ok", "select unit, count(*) from ok group by unit --"), None)
    print("Eligible per unit:", " | ".join(f"{u} {n}" for u, n in cur.fetchall()))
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
    for t in ["Leads, first: the Call Desk's vaccine reasons (VetBuddy reminders, the vaccine chart, anti-rabies course) - lists of the last 90 days and tomorrow's list.",
              "Then, to fill each unit: annual vaccine due (last vaccination 11-15 months ago), then vaccine course overdue",
              "(last primary/booster dose 25-365 days ago, nothing since), then vaccination check (last vaccine 9-24 months ago) - from VetBuddy bills. Pets vaccinated since are removed.",
              "Removed: booked / DND / deceased / wrong number on the Call Desk (30 days), the DND list and the deceased-pet list. One row per number.",
              f"Up to {PER} per active unit (VetBuddy bills in the last 30 days), nearest due date first.",
              f"Made {date.today():%d-%m-%Y}."]:
        sm.append([t])
    sm.column_dimensions["A"].width = 40
    out = Path(os.environ.get("OUTPUT_DIR", "/tmp/vx")); out.mkdir(parents=True, exist_ok=True)
    tag = os.environ.get("SET_NAME", "").strip()
    f = out / f"Vaccine_Due_Leads_{tag + '_' if tag else ''}{date.today():%Y-%m-%d}.xlsx"; wb.save(f)
    print("Rows:", len(rows), "| per unit:", " | ".join(f"{u.title()} {n}" for u, n in per.items()))
    # save next to the call log master in SharePoint (private OneDrive of sanchureports)
    import vetbuddy_sales_export as vx
    from urllib.parse import quote
    import requests
    h = {"Authorization": f"Bearer {vx.graph_token()}"}
    site = os.environ.get("SP_CALLLOG_SITE_URL", ""); lib = os.environ.get("SP_CALLLOG_LIBRARY", "Documents")
    master = os.environ.get("SP_CALLLOG_MASTER_PATH", "Sanchu Reports/Backend Call Log Report.xlsx").strip("/")
    drive = vx.sp_drive(h, site, lib)
    r = requests.get(f"{vx.GRAPH}/drives/{drive['id']}/root:/{quote(master)}", headers=h, timeout=60)
    vx._check(r, "Finding the call log master")
    folder = "/".join(master.split("/")[:-1]) or "Sanchu Reports"
    vx.sp_put_file(h, r.json()["parentReference"]["driveId"], f, f"{folder}/{f.name}")
    print("Saved to SharePoint:", f"{folder}/{f.name}")
    # encrypted copy for Claude's session (random AES key, RSA-encrypted to tools/export_pub.pem; private key is not in the repo)
    import subprocess
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    if os.environ.get("ENCRYPTED_COPY") and pub.exists():
        k = out / "k.bin"; k.write_bytes(os.urandom(32))
        subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep",
                        "-in", str(k), "-out", str(out / "key.enc")], check=True)
        subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(f), "-out", str(out / "export.bin"),
                        "-pass", f"file:{k}"], check=True)
        k.unlink()
    f.unlink()

if __name__ == "__main__":
    main()
