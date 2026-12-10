#!/usr/bin/env python3
"""On demand (10 Dec 2026): Madurai + Coimbatore data for an analysis, encrypted to tools/export_pub.pem.
  vb.csv    VetBuddy master lines of those units (selected columns) + first-ever bill date of the pet (any unit)
  gf_*.csv  Gofrugal MTD sales / returns rows of those outlets, one newest file per month since May 2026
  ap.csv    Appointment Status master rows of those clinics (no phone / email columns)
Logs counts only (public log)."""
import csv, datetime as dt, io, os, re, subprocess, sys, tarfile, zipfile
from pathlib import Path
from urllib.parse import quote
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import master_sheet as ms  # noqa: E402
import vetbuddy_sales_export as vs  # noqa: E402
import vetbuddy_appointments_export as ap  # noqa: E402

UNITS = re.compile(r"madurai|coimbatore|saibaba", re.I)
VB_COLS = ["Date", "Invoice #", "Client ID", "Patient", "Species", "Services and Goods", "Goods / Services",
           "Plan Category", "Plan SubCategory", "Qty", "Net Sales", "Net Return", "Doctor", "Sales Person",
           "Sales Type", "Billed Clinic"]


def stream_rows(path, sheet=None):
    z = zipfile.ZipFile(path)
    part = ap._sheet_part(z, sheet)[0] if sheet else ms._sheet_part(z)
    ss = ms.shared_strings(z)
    hdr = None
    for kind, row in ms.stream_sheet(z, part):
        if kind != "row":
            continue
        if hdr is None:
            hdr = {}
            for i in range(60):
                v = ms.cell_value(row, ms.col_letter(i), ss)
                if v not in (None, ""):
                    hdr[str(v).strip()] = ms.col_letter(i)
            yield "hdr", hdr
            continue
        yield "row", (row, ss)
    z.close()


def get_file(h, drive_id, path, dest):
    r = requests.get(f"{vs.GRAPH}/drives/{drive_id}/root:/{quote(path)}", headers=h, timeout=60)
    r.raise_for_status()
    it = r.json()
    with requests.get(f"{vs.GRAPH}/drives/{drive_id}/items/{it['id']}/content", headers=h, stream=True, timeout=900) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as f:
            for b in resp.iter_content(1 << 20):
                f.write(b)


def main():
    out = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); raw = out / "raw"; raw.mkdir(parents=True, exist_ok=True)
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    # 1. VetBuddy master
    md = vs.sp_drive(h, vs.SP_MASTER_SITE_URL, vs.SP_MASTER_LIBRARY)
    mp = out / "m.xlsx"; get_file(h, md["id"], vs.SP_MASTER_PATH.strip("/"), mp)
    first, keep, hdr = {}, [], None
    for kind, x in stream_rows(mp):
        if kind == "hdr":
            hdr = x
            print("master columns found:", sum(c in hdr for c in VB_COLS), "of", len(VB_COLS))
            continue
        row, ss = x
        vals = [ms.cell_value(row, hdr[c], ss) if c in hdr else None for c in VB_COLS]
        try:
            d = float(vals[0])
        except (TypeError, ValueError):
            continue
        pet = (str(vals[2]).split(".")[0].strip(), str(vals[3] or "").strip().lower())
        if pet not in first or d < first[pet]:
            first[pet] = d
        if UNITS.search(str(vals[-1] or "")):
            keep.append(vals)
    mp.unlink()
    with open(raw / "vb.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(VB_COLS + ["Pet first bill (serial)"])
        for v in keep:
            pet = (str(v[2]).split(".")[0].strip(), str(v[3] or "").strip().lower())
            w.writerow(v + [first.get(pet)])
    print("VetBuddy lines:", len(keep))
    # 2. Gofrugal MTD files, newest per month since 2026-05
    sd = vs.sp_drive(h)["id"]
    pick = {}
    for folder in ["Gofrugal Upload", "Gofrugal Archive"]:
        url = f"{vs.GRAPH}/drives/{sd}/root:/{quote(folder)}:/children?$top=999&$select=name,id"
        while url:
            r = requests.get(url, headers=h, timeout=60)
            if r.status_code == 404:
                break
            j = r.json()
            for it in j.get("value", []):
                m = re.match(r"Gofrugal_Pharmacy_MTD_(\d{4}-\d{2})-\d{2}_to_(\d{4}-\d{2}-\d{2})\.xlsx$", it["name"])
                if m and m.group(1) >= "2026-05" and (m.group(1) not in pick or m.group(2) > pick[m.group(1)][0]):
                    pick[m.group(1)] = (m.group(2), it)
            url = j.get("@odata.nextLink")
    import openpyxl
    for mon, (_, it) in sorted(pick.items()):
        b = requests.get(f"{vs.GRAPH}/drives/{sd}/items/{it['id']}/content", headers=h, timeout=600).content
        wb = openpyxl.load_workbook(io.BytesIO(b), read_only=True, data_only=True)
        for sh in ("Sales", "Returns"):
            if sh not in wb.sheetnames:
                continue
            rows = wb[sh].iter_rows(values_only=True)
            head = [str(c or "") for c in next(rows)]
            oc = next((i for i, c in enumerate(head) if "outlet" in c.lower()), None)
            drop = {i for i, c in enumerate(head) if re.search(r"phone|mobile|email|customer name|address", c, re.I)}
            n = 0
            with open(raw / f"gf_{sh.lower()}_{mon}.csv", "w", newline="") as f:
                w = csv.writer(f); w.writerow([c for i, c in enumerate(head) if i not in drop])
                for r_ in rows:
                    if oc is not None and r_[oc] and UNITS.search(str(r_[oc])):
                        w.writerow([c for i, c in enumerate(r_) if i not in drop]); n += 1
            print("Gofrugal", mon, sh, n, "rows from", it["name"])
    # 3. Appointment Status master
    adr = vs.sp_drive(h, ap.APPT_SITE_URL, ap.APPT_LIBRARY)
    apath = out / "a.xlsx"; get_file(h, adr["id"], ap.APPT_MASTER_PATH.strip("/"), apath)
    cols = ["Appointment ID", "Creation Time", "Appointment Time", "Patient", "Status", "Appointment Type",
            "Complaint", "Resource Details", "Created By", "Clinic"]
    n, hdr = 0, None
    with open(raw / "ap.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(cols)
        for kind, x in stream_rows(apath, ap.APPT_SHEET):
            if kind == "hdr":
                hdr = x; continue
            row, ss = x
            vals = [ms.cell_value(row, hdr[c], ss) if c in hdr else None for c in cols]
            if UNITS.search(str(vals[-1] or "")):
                w.writerow(vals); n += 1
    apath.unlink()
    print("Appointments:", n)
    tar = out / "x.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        t.add(raw, arcname="raw")
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = out / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(out / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(tar), "-out", str(out / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); tar.unlink()
    import shutil; shutil.rmtree(raw)
    print("bundle", round((out / "export.bin").stat().st_size / 1e6, 1), "MB")


if __name__ == "__main__":
    main()
