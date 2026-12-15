import datetime as dt, os, subprocess, sys
from pathlib import Path
sys.path.insert(0, os.getcwd())
import gofrugal as G
out = Path(os.environ["OUTPUT_DIR"]); out.mkdir(parents=True, exist_ok=True)
s = G.Session(); s.login()
(out / "to.csv").write_text(s.export_csv((30000005, "Transfer Out - Item Wise"), dt.date(2026, 11, 20), dt.date.today()))
subprocess.run(["zip", "-q", "-j", str(out / "p.zip"), str(out / "to.csv")], check=True)
k = out / "k.txt"; k.write_bytes(os.urandom(32).hex().encode())
subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", "tools/export_pub.pem", "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(out / "key.enc")], check=True)
subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(out / "p.zip"), "-out", str(out / "export.bin"), "-pass", f"file:{k}"], check=True)
