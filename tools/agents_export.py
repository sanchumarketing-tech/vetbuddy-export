#!/usr/bin/env python3
"""One-off: Call Desk agents (name, department, VetBuddy logins) + Corefactor agent number -> name, encrypted
to tools/export_pub.pem (public repo: the log prints counts only)."""
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402

def main():
    con = vs.connect(); cur = con.cursor(); out = []
    cur.execute("""select name, coalesce(department, ''), array_to_string(vb_logins, ','), array_to_string(units, ','), active, email
                     from calldesk.agents where deleted_at is null order by name""")
    rows = cur.fetchall(); print("AGENTS", len(rows)); out.append("AGENTS")
    out += ["\t".join("" if v is None else str(v) for v in r) for r in rows]
    cur.execute("""select right(regexp_replace(n.agent, '\\D', '', 'g'), 10) num, m.agent nm, count(*)
                     from calldesk.calls n join calldesk.calls m
                       on m.source = 'Corefactor' and m.phone = n.phone and abs(extract(epoch from m.call_at - n.call_at)) <= 3
                      and m.agent !~ '^\\+?[0-9 -]{10,}$' and m.agent not in ('UNKNOWN', '')
                    where n.source = 'Corefactor' and n.agent ~ '^\\+?[0-9 -]{10,}$'
                    group by 1, 2 order by 1, 3 desc""")
    rows = cur.fetchall(); print("NUMMAP", len(rows)); out.append("NUMMAP")
    out += ["\t".join(str(v) for v in r) for r in rows]
    cur.execute("""select right(regexp_replace(agent, '\\D', '', 'g'), 10), count(*), max(call_at)::date from calldesk.calls
                    where source = 'Corefactor' and agent ~ '^\\+?[0-9 -]{10,}$' and call_at >= now() - interval '20 days' group by 1 order by 2 desc""")
    rows = cur.fetchall(); print("NUMS", len(rows)); out.append("NUMS")
    out += ["\t".join(str(v) for v in r) for r in rows]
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
