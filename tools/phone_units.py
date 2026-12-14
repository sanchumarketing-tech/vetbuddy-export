#!/usr/bin/env python3
"""11 Dec 2026: last visited clinic per phone number, from the VetBuddy master workbooks (old 2019-2025 + current).
Bills before 20 Dec 2025 have no clinic in the database (unit 'UNMAPPED'), so Bangalore (Koramangala / Whitefield)
customers slipped into the Call Desk. Read-only: writes phone / last clinic / last date / all clinics as an encrypted file; the SQL built from it
(run by the owner in pgAdmin) fills calldesk.phone_unit and then:
  * puts every Bangalore customer on the Call Desk exclusion list - strict: the last known visit was at Koramangala /
    Whitefield, or the number was never billed at a Tamil Nadu clinic;
  * removes every Bangalore row from today's and later lists (worked or not) and from the follow-ups;
  * writes the last visited clinic on today's list rows that show UNMAPPED;
  * tops the lists back up.
The log prints counts only (public repo)."""
import datetime as dt
import re
import sys
from pathlib import Path
from urllib.parse import quote

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import master_sheet as ms  # noqa: E402
import vetbuddy_sales_export as vs  # noqa: E402

BLR = re.compile(r"koramangala|whitefield|bangalore|bengaluru", re.I)


def unit_of(s):
    s = str(s or "").strip()
    m = re.search(r"Hospital\s*[-,]\s*([A-Za-z0-9 ]+?)\s*\(", s)
    u = (m.group(1) if m else s).strip().title()
    return "Neelangarai" if u == "Palavakkam" else u


def norm(p):
    s = str(p or "").strip()
    s = re.sub(r"\.0+$", "", s)            # numbers stored as 9876543210.0
    d = re.sub(r"\D", "", s)[-10:]
    return d if re.fullmatch(r"[6-9]\d{9}", d) else None


def scan(path, acc):
    z = zipfile_open(path)
    part, ss = ms._sheet_part(z), ms.shared_strings(z)
    cols, n = None, 0
    for kind, row in ms.stream_sheet(z, part):
        if kind != "row":
            continue
        if cols is None:
            hdr = {}
            for i in range(90):
                v = ms.cell_value(row, ms.col_letter(i), ss)
                if v not in (None, ""):
                    hdr[str(v).strip().lower()] = ms.col_letter(i)
            clin = (hdr.get("billed clinic") or hdr.get("clinic (billed clinic)")
                    or next((c for k, c in hdr.items() if "billed clinic" in k), None))
            ph = next((c for k, c in hdr.items() if re.search(r"(client|primary|customer|owner).*(phone|mobile)|^phone|^mobile", k)), None)
            date = hdr.get("date") or next((c for k, c in hdr.items() if k.startswith("date") or k == "invoice date"), None)
            cols = (date, clin, ph)
            print("columns:", cols, [k for k in hdr if re.search("clinic|phone|mobile|date", k)])
            if None in cols:
                print("missing a column - file skipped")
                return
            continue
        d = ms.cell_value(row, cols[0], ss)
        try:
            d = (ms.EPOCH + dt.timedelta(days=float(d))).date()
        except (TypeError, ValueError):
            continue
        p = norm(ms.cell_value(row, cols[2], ss))
        c = ms.cell_value(row, cols[1], ss)
        if not p or not c:
            continue
        u = unit_of(c)
        n += 1
        o = acc.get(p)
        if o is None:
            acc[p] = [d, u, {u}]
        else:
            o[2].add(u)
            if d >= o[0]:
                o[0], o[1] = d, u
    print("rows used:", n, "numbers so far:", len(acc))


def zipfile_open(p):
    import zipfile
    return zipfile.ZipFile(p)


def main():
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive = vs.sp_drive(h, vs.SP_MASTER_SITE_URL, vs.SP_MASTER_LIBRARY)
    folder = vs.SP_MASTER_PATH.strip("/").rsplit("/", 1)[0]
    r = requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(folder)}:/children?$top=999&$select=name,id,size",
                     headers=h, timeout=60)
    r.raise_for_status()
    files = [it for it in r.json()["value"] if re.search(r"vetbuddy master data", it["name"], re.I)
             and it["name"].lower().endswith(".xlsx") and "live" not in it["name"].lower()]
    acc = {}
    for f in sorted(files, key=lambda f: f["name"]):
        p = vs.OUTPUT_DIR / "pu" / "m.xlsx"
        p.parent.mkdir(parents=True, exist_ok=True)
        with requests.get(f"{vs.GRAPH}/drives/{drive['id']}/items/{f['id']}/content", headers=h, stream=True, timeout=900) as resp:
            resp.raise_for_status()
            with open(p, "wb") as fh:
                for b in resp.iter_content(1 << 20):
                    fh.write(b)
        print("==", f["name"])
        scan(p, acc)
        p.unlink()
    units = {}
    for o in acc.values():
        units[o[1]] = units.get(o[1], 0) + 1
    print("last visited clinic (numbers):", sorted(units.items(), key=lambda kv: -kv[1])[:30])

    # read-only: encrypted text file (tools/export_pub.pem) -> SQL file the owner runs in pgAdmin
    import os, subprocess
    d = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); d.mkdir(parents=True, exist_ok=True)
    f = d / "x.txt"
    with open(f, "w") as fh:
        for p, (dd, u, us) in acc.items():
            fh.write("\t".join([p, u, dd.isoformat(), "|".join(sorted(us))]) + "\n")
    blr_last = sum(1 for o in acc.values() if BLR.search(o[1]))
    print("numbers:", len(acc), "last visit Bangalore:", blr_last)
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = d / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep",
                    "-in", str(k), "-out", str(d / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(f), "-out", str(d / "export.bin"),
                    "-pass", f"file:{k}"], check=True)
    k.unlink(); f.unlink()

if __name__ == "__main__":
    main()
