#!/usr/bin/env python3
"""One-off helper: DND + deceased phone numbers as an encrypted text file (tools/export_pub.pem) for lead-list builds.
The log prints counts only (public repo)."""
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402

def main():
    con = vs.connect(); cur = con.cursor(); out = []
    for tag, q in [("DND", "select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.exclusions where reason = 'dnd' "
                           "union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.queue where outcome = 'dnd'"),
                   ("DEAD", "select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_map where all_dead "
                            "union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_marked where phone is not null")]:
        cur.execute(q); ps = sorted({p for (p,) in cur.fetchall() if p})
        print(tag, len(ps)); out.append(tag); out += ps
    con.close()
    d = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); d.mkdir(parents=True, exist_ok=True)
    f = d / "x.txt"; f.write_text("\n".join(out))
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = d / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(d / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(f), "-out", str(d / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); f.unlink()

if __name__ == "__main__":
    main()
