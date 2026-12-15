"""Read-only SQL runner (15 Dec 2026). SQL_FILE: statements separated by ';;'.
A statement starting with '--print' prints its rows (use only for counts / item names, never phones);
every other result set is written to <n>.csv and the zip is encrypted (export.bin + key.enc)."""
import csv, os, subprocess, sys
from pathlib import Path
sys.path.insert(0, os.getcwd())
import vetbuddy_sql as vq
out = Path(os.environ["OUTPUT_DIR"]); out.mkdir(parents=True, exist_ok=True)
sql = Path(os.environ["SQL_FILE"]).read_text()
files = []
with vq.connect() as con:
    con.read_only = True
    with con.cursor() as cur:
        cur.execute("set statement_timeout = '15min'")
        for i, st in enumerate([s.strip() for s in sql.split(";;") if s.strip()]):
            cur.execute(st)
            if cur.description is None:
                print("stmt", i, "ok"); continue
            cols = [d.name for d in cur.description]; rows = cur.fetchall()
            if st.startswith("--print"):
                print("PRINT", i, cols)
                for r in rows[:400]: print("  ", [str(x)[:70] for x in r])
            else:
                f = out / f"{i}.csv"; files.append(str(f))
                with open(f, "w", newline="") as fh:
                    w = csv.writer(fh); w.writerow(cols); w.writerows(rows)
                print("EXPORT", i, len(rows), "rows")
if files:
    subprocess.run(["zip", "-q", "-j", str(out / "p.zip")] + files, check=True)
    k = out / "k.txt"; k.write_bytes(os.urandom(32).hex().encode())
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", "tools/export_pub.pem", "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(out / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(out / "p.zip"), "-out", str(out / "export.bin"), "-pass", f"file:{k}"], check=True)
