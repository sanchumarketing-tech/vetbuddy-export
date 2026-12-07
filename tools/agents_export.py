#!/usr/bin/env python3
"""One-off: today's Corefactor calls in the database (phone, time, direction, agent number), encrypted
to tools/export_pub.pem (public repo: the log prints counts only)."""
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402

def main():
    con = vs.connect(); cur = con.cursor()
    cur.execute("""select phone, to_char(call_at, 'HH24:MI:SS'), coalesce(direction,''), right(regexp_replace(coalesce(agent,''),'\\D','','g'),10)
                     from calldesk.calls where source = 'Corefactor' and call_at >= current_date order by call_at""")
    rows = cur.fetchall(); print("ROWS", len(rows))
    d = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); d.mkdir(parents=True, exist_ok=True)
    f = d / "x.txt"; f.write_text("\n".join("\t".join(map(str, r)) for r in rows))
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = d / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(d / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(f), "-out", str(d / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); f.unlink()

if __name__ == "__main__":
    main()
