"""15 Dec 2026: pull Gofrugal 3123 (+3126) and the VetBuddy MTD file for FROM..TO, encrypted for local work.
Log: headers, PO value counts, line counts - no customer data."""
import csv, datetime as dt, io, json, os, subprocess, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, os.getcwd())
import gofrugal as G
import adyar_daily as A
from adyar_daily import vs
F, T = dt.date.fromisoformat(os.environ["FROM"]), dt.date.fromisoformat(os.environ["TO"])
out = Path(os.environ["OUTPUT_DIR"]); out.mkdir(parents=True, exist_ok=True)
s = G.Session(); s.login()
m = s.s.get(f"{G.BASE}/smartreport/meta/", params={"reportId": 3123, "productId": G.PRODUCT_ID, "isShortCut": "false",
            "referrerProduct": "", "companyCode": "", "isHQ": "false"}, timeout=60)
name = "Sales Detail"
try:
    j = m.json(); name = j.get("reportName") or j.get("reportname") or (j.get("report") or {}).get("reportName") or name
    print("META keys:", list(j)[:30])
except ValueError:
    print("META not json", m.status_code)
print("3123 name:", name)
for rid, nm, fn in ((3123, name, "gf3123.csv"), (3126, "Sales Return Detail - Itemwise", "gf3126.csv")):
    txt = s.export_csv((rid, nm), F, T)
    (out / fn).write_text(txt)
    rows = list(csv.reader(io.StringIO(txt)))
    print(rid, "rows", len(rows))
    for i, r in enumerate(rows[:6]):
        if any(c.strip() for c in r): print(rid, "ROW", i, [c for c in r][:80] if i < 3 else len(r))
    if rid == 3123:
        hi = next((i for i, r in enumerate(rows[:20]) if any("outlet" in c.lower() for c in r)), 0)
        h = rows[hi]; print("HEADER:", h)
        for c in h:
            if c.strip().lower().startswith("po") or "p.o" in c.lower() or "order" in c.lower():
                k = h.index(c); print("COL", c, Counter(r[k].strip() for r in rows[hi+1:] if len(r) > k).most_common(15))
h = {"Authorization": f"Bearer {vs.graph_token()}"}; drive = vs.sp_drive(h)["id"]
vbi = A.pick_mtd(h, drive, A.FOLDERS_VB, "VetBuddy_GoodsServices", T); print("VB file", vbi["name"])
(out / "vb.xlsx").write_bytes(A.get(h, drive, vbi["id"]))
gfi = A.pick_mtd(h, drive, A.FOLDERS_GF, "Gofrugal_Pharmacy", T); print("GF3111 file", gfi["name"])
(out / "gf3111.xlsx").write_bytes(A.get(h, drive, gfi["id"]))
subprocess.run(["zip", "-q", "-j", str(out / "p.zip")] + [str(out / f) for f in ("gf3123.csv", "gf3126.csv", "vb.xlsx", "gf3111.xlsx")], check=True)
k = out / "k.txt"; k.write_bytes(os.urandom(32).hex().encode())
subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", "tools/export_pub.pem", "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(out / "key.enc")], check=True)
subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(out / "p.zip"), "-out", str(out / "export.bin"), "-pass", f"file:{k}"], check=True)
