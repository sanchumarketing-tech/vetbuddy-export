#!/usr/bin/env python3
"""
One-off (3 Dec 2026): one Lab Desk login per unit - email sanchu<unit>@sanchu.co.in, name "Sanchu <Unit>", role agent,
that unit only, a new random 6-digit PIN (an existing login with that email gets the new PIN and the unit).
The PINs never reach the log (public repo): the Excel goes to SharePoint next to the call log master, plus an encrypted
copy (tools/export_pub.pem) on the temporary branch tmp-export for pickup.
"""
import os, secrets, subprocess, sys
from datetime import date
from pathlib import Path
from urllib.parse import quote
import openpyxl, requests
from openpyxl.styles import Font, PatternFill
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sales_export as vx  # noqa: E402
import vetbuddy_sql as vs  # noqa: E402

UNITS = ["ADYAR", "ANNA NAGAR", "NEELANGARAI", "VELACHERY", "VALASARAVAKKAM", "CH VET ON WHEELS", "COIMBATORE",
         "CBE VET ON WHEELS", "MADURAI", "MADURAI VET ON WHEELS", "TRICHY"]   # = the Lab Desk unit list


def main():
    out = Path(os.environ.get("OUTPUT_DIR", "/tmp/lx")); out.mkdir(parents=True, exist_ok=True)
    con = vs.connect(); cur = con.cursor()
    rows = []
    for u in UNITS:
        email = "sanchu" + u.lower().replace(" ", "") + "@sanchu.co.in"
        name = "Sanchu " + u.title()
        pin = f"{secrets.randbelow(900000) + 100000}"
        cur.execute("select id from lab.agents where lower(email) = %s or lower(name) = lower(%s)", (email, name))
        r = cur.fetchone()
        if r:
            cur.execute("""update lab.agents set email = %s, name = %s, units = %s, active = true,
                             pin_hash = extensions.crypt(%s, extensions.gen_salt('bf')), failed = 0, locked_until = null where id = %s""",
                        (email, name, [u], pin, r[0]))
            how = "updated"
        else:
            cur.execute("""insert into lab.agents (email, name, role, units, active, pin_hash, created_by)
                           values (%s, %s, 'agent', %s, true, extensions.crypt(%s, extensions.gen_salt('bf')), 'setup 3 Dec 2026')""",
                        (email, name, [u], pin))
            how = "created"
        rows.append((u.title(), name, email, pin, "Agent", how))
    con.commit(); con.close()
    print("Lab Desk unit logins:", ", ".join(f"{r[0]} ({r[5]})" for r in rows))
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Lab Desk logins"
    ws.append(["Unit", "Name", "Login (email)", "PIN", "Role", "Note"])
    for r in rows:
        ws.append(list(r[:5]) + [f"Login {r[5]} on {date.today():%d-%m-%Y}"])
    for c in ws["D"][1:]:
        c.number_format = "@"
    for i, w in enumerate([24, 30, 40, 10, 10, 30], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="1F4E78")
    ws.append([]); ws.append(["Sign in at https://sanchu-labdesk.vercel.app/ with the email (or the name) and the PIN. Each login sees only its unit."])
    f = out / f"LabDesk_Unit_Logins_{date.today():%Y-%m-%d}.xlsx"; wb.save(f)
    h = {"Authorization": f"Bearer {vx.graph_token()}"}
    master = os.environ.get("SP_CALLLOG_MASTER_PATH", "Sanchu Reports/Backend Call Log Report.xlsx").strip("/")
    drive = vx.sp_drive(h, os.environ.get("SP_CALLLOG_SITE_URL", ""), os.environ.get("SP_CALLLOG_LIBRARY", "Documents"))
    r = requests.get(f"{vx.GRAPH}/drives/{drive['id']}/root:/{quote(master)}", headers=h, timeout=60)
    vx._check(r, "Finding the call log master")
    folder = "/".join(master.split("/")[:-1]) or "Sanchu Reports"
    vx.sp_put_file(h, r.json()["parentReference"]["driveId"], f, f"{folder}/{f.name}")
    print("Saved to SharePoint:", f"{folder}/{f.name}")
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = out / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep",
                    "-in", str(k), "-out", str(out / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(f), "-out", str(out / "export.bin"),
                    "-pass", f"file:{k}"], check=True)
    k.unlink(); f.unlink()


if __name__ == "__main__":
    main()
