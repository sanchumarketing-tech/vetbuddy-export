#!/usr/bin/env python3
"""On demand (11 Dec 2026): customers of one unit from Vetbuddy Master Data 2 - phone, parent, pet, species, last bill.
UNIT env = regex on the Billed Clinic (default madurai). Encrypted to tools/export_pub.pem; log prints counts only."""
import os, re, subprocess, sys, datetime as dt
from pathlib import Path
from urllib.parse import quote
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import master_sheet as ms  # noqa: E402
import vetbuddy_sales_export as vs  # noqa: E402

UNIT = re.compile(os.environ.get("UNIT", "madurai"), re.I)


def main():
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive = vs.sp_drive(h, vs.SP_MASTER_SITE_URL, vs.SP_MASTER_LIBRARY)
    folder = vs.SP_MASTER_PATH.strip("/").rsplit("/", 1)[0]
    r = requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(folder)}:/children?$top=999&$select=name,id,size",
                     headers=h, timeout=60)
    r.raise_for_status()
    f = next(it for it in r.json()["value"] if it["name"].lower() == "vetbuddy master data 2.xlsx")
    d = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); d.mkdir(parents=True, exist_ok=True)
    p = d / "m.xlsx"
    with requests.get(f"{vs.GRAPH}/drives/{drive['id']}/items/{f['id']}/content", headers=h, stream=True, timeout=900) as resp:
        resp.raise_for_status()
        with open(p, "wb") as fh:
            for b in resp.iter_content(1 << 20):
                fh.write(b)
    import zipfile
    z = zipfile.ZipFile(p)
    part, ss = ms._sheet_part(z), ms.shared_strings(z)
    cols, n = None, 0
    out = open(d / "x.txt", "w")
    for kind, row in ms.stream_sheet(z, part):
        if kind != "row":
            continue
        if cols is None:
            hdr = {}
            for i in range(90):
                v = ms.cell_value(row, ms.col_letter(i), ss)
                if v not in (None, ""):
                    hdr[str(v).strip().lower()] = ms.col_letter(i)
            print("headers:", list(hdr))
            pick = lambda *names: next((hdr[k] for k in names if k in hdr), None)
            cols = {"date": pick("date"), "clinic": pick("billed clinic"), "phone": pick("primary phone"),
                    "client": pick("client", "client name", "customer", "customer name", "parent name", "owner"),
                    "cid": pick("client id"), "pet": pick("patient", "patient name", "pet", "pet name"),
                    "species": pick("species"), "breed": pick("breed"), "pid": pick("patient id", "pet id")}
            print("columns:", cols)
            continue
        c = ms.cell_value(row, cols["clinic"], ss)
        if not c or not UNIT.search(str(c)):
            continue
        dv = ms.cell_value(row, cols["date"], ss)
        try:
            dv = (ms.EPOCH + dt.timedelta(days=float(dv))).date().isoformat()
        except (TypeError, ValueError):
            dv = ""
        vals = [str(ms.cell_value(row, cols[k], ss) or "").replace("\t", " ").replace("\n", " ") if cols[k] else ""
                for k in ("phone", "cid", "client", "pet", "pid", "species", "breed")]
        out.write("\t".join(vals + [dv]) + "\n")
        n += 1
    out.close(); z.close(); p.unlink()
    print("unit lines:", n)
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = d / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep",
                    "-in", str(k), "-out", str(d / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(d / "x.txt"), "-out",
                    str(d / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); (d / "x.txt").unlink()


if __name__ == "__main__":
    main()
