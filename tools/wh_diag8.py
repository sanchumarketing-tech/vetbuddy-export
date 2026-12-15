import csv, io, os, sys, datetime as dt, subprocess
from collections import Counter
from pathlib import Path
sys.path.insert(0, os.getcwd())
import gofrugal as G
out = Path(os.environ["OUTPUT_DIR"]); out.mkdir(parents=True, exist_ok=True)
s = G.Session(); s.login()
for rid, nm, fn in ((30000001, "Receipt Note Summary", "rn.csv"), (30000004, "Transfer In - Item Wise", "ti.csv")):
    try:
        txt = s.export_csv((rid, nm), dt.date(2026, 11, 20), dt.date.today())
    except Exception as e:  # noqa
        print("FAIL", rid, str(e)[:300]); continue
    (out / fn).write_text(txt)
    rows = list(csv.reader(io.StringIO(txt)))
    print(rid, "rows", len(rows))
    for k, r in enumerate(rows[:6]): print(rid, "R", k, r[:20])
    h = rows[3] if len(rows) > 3 else []
    for c in h:
        if any(x in c.lower() for x in ("status", "branch", "outlet")):
            k = h.index(c); print(rid, "COL", c, Counter(r[k] for r in rows[5:] if len(r) > k).most_common(15))
fs = [str(out / f) for f in ("rn.csv", "ti.csv") if (out / f).exists()]
subprocess.run(["zip", "-q", "-j", str(out / "p.zip")] + fs, check=True)
k = out / "k.txt"; k.write_bytes(os.urandom(32).hex().encode())
subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", "tools/export_pub.pem", "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(out / "key.enc")], check=True)
subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(out / "p.zip"), "-out", str(out / "export.bin"), "-pass", f"file:{k}"], check=True)
