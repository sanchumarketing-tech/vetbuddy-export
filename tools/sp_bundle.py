#!/usr/bin/env python3
"""One-off (9 Dec 2026): bundle report files from SharePoint for an analysis, encrypted to tools/export_pub.pem.
Picks: VetBuddy_GoodsServices / Gofrugal_Pharmacy MTD files (newest per month, from 2026-10), and the
Appointment Status / AppointmentsCreated day files from 2026-10-01. The log prints file names and sizes only."""
import os, re, subprocess, sys, tarfile
from pathlib import Path
from urllib.parse import quote
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sales_export as vs  # noqa: E402

FOLDERS = ["CRM Upload", "CRM Archive", "Gofrugal Upload", "Gofrugal Archive", "Appointment Status Archive"]
SINCE = os.environ.get("BUNDLE_SINCE", "2026-10-01")


def children(h, drive, folder):
    url = f"{vs.GRAPH}/drives/{drive}/root:/{quote(folder)}:/children?$top=999&$select=name,size,lastModifiedDateTime,id"
    out = []
    while url:
        r = requests.get(url, headers=h, timeout=60)
        if r.status_code == 404:
            return out
        r.raise_for_status()
        j = r.json(); out += j.get("value", []); url = j.get("@odata.nextLink")
    return out


def main():
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive = vs.sp_drive(h)["id"]
    pick = {}
    for f in FOLDERS:
        for it in children(h, drive, f):
            n = it["name"]
            m = re.match(r"(VetBuddy_GoodsServices|Gofrugal_Pharmacy)_MTD_(\d{4}-\d{2})-\d{2}_to_(\d{4}-\d{2}-\d{2})\.xlsx$", n)
            if m and m.group(3) >= SINCE:
                k = (m.group(1), m.group(2))
                if k not in pick or m.group(3) > pick[k][0]:
                    pick[k] = (m.group(3), f, it)
                continue
            m = re.match(r"VetBuddy_(AppointmentStatus|AppointmentsCreated)_(\d{4}-\d{2}-\d{2})\.xlsx$", n)
            if m and m.group(2) >= SINCE:
                pick[(m.group(1), m.group(2))] = (m.group(2), f, it)
    d = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); raw = d / "raw"; raw.mkdir(parents=True, exist_ok=True)
    for k, (_, f, it) in sorted(pick.items()):
        r = requests.get(f"{vs.GRAPH}/drives/{drive}/items/{it['id']}/content", headers=h, timeout=300)
        r.raise_for_status()
        (raw / it["name"]).write_bytes(r.content)
        print(f"{f}/{it['name']}  {len(r.content)/1e6:.1f} MB")
    tar = d / "x.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        t.add(raw, arcname="raw")
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = d / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(d / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(tar), "-out", str(d / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); tar.unlink()
    import shutil; shutil.rmtree(raw)
    print("bundle", (d / "export.bin").stat().st_size / 1e6, "MB")


if __name__ == "__main__":
    main()
