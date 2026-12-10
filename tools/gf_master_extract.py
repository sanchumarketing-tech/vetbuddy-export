#!/usr/bin/env python3
"""On demand (10 Dec 2026): Madurai + Coimbatore rows of "Gofrugal Master Data.xlsx" (all sheets), encrypted.
Personal columns (phone, mobile, email, address, customer name) are dropped. Logs counts only."""
import csv, os, re, subprocess, sys, tarfile
from pathlib import Path
from urllib.parse import quote
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sales_export as vs  # noqa: E402
UNITS = re.compile(r"madurai|coimbatore|saibaba", re.I)


def main():
    out = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); raw = out / "raw"; raw.mkdir(parents=True, exist_ok=True)
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    d = vs.sp_drive(h, vs.SP_MASTER_SITE_URL, vs.SP_MASTER_LIBRARY)["id"]
    path = vs.SP_MASTER_PATH.strip("/").rsplit("/", 1)[0] + "/Gofrugal Master Data.xlsx"
    it = requests.get(f"{vs.GRAPH}/drives/{d}/root:/{quote(path)}", headers=h, timeout=60).json()
    p = out / "g.xlsx"
    with requests.get(f"{vs.GRAPH}/drives/{d}/items/{it['id']}/content", headers=h, stream=True, timeout=900) as r:
        r.raise_for_status()
        with open(p, "wb") as f:
            for b in r.iter_content(1 << 20):
                f.write(b)
    import openpyxl
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    print("sheets:", wb.sheetnames)
    for sh in wb.sheetnames:
        rows = wb[sh].iter_rows(values_only=True)
        head = None
        for r_ in rows:
            if r_ and any(c is not None for c in r_):
                head = [str(c or "") for c in r_]; break
        if not head:
            continue
        oc = [i for i, c in enumerate(head) if re.search(r"outlet|branch|store|location", c, re.I)]
        drop = {i for i, c in enumerate(head) if re.search(r"phone|mobile|email|customer name|address", c, re.I)}
        n = 0
        with open(raw / f"gfm_{re.sub(r'[^A-Za-z0-9]+', '_', sh)}.csv", "w", newline="") as f:
            w = csv.writer(f); w.writerow([c for i, c in enumerate(head) if i not in drop])
            for r_ in rows:
                if any(r_[i] and UNITS.search(str(r_[i])) for i in oc if i < len(r_)):
                    w.writerow([c for i, c in enumerate(r_) if i not in drop]); n += 1
        print(sh, "outlet cols", len(oc), "rows kept", n)
    p.unlink()
    tar = out / "x.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        t.add(raw, arcname="raw")
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = out / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(out / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(tar), "-out", str(out / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); tar.unlink()


if __name__ == "__main__":
    main()
