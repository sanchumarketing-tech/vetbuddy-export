#!/usr/bin/env python3
"""On demand (14 Dec 2026): per phone number, the latest Corefactor / Runo call (calldesk.calls) and the latest
Call Desk list row (calldesk.queue) - for follow-up status sheets. Encrypted to tools/export_pub.pem; counts only in the log."""
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vsql  # noqa: E402


def clean(v):
    return "" if v is None else str(v).replace("\t", " ").replace("\n", " ").replace("\r", " ")


def main():
    con = vsql.connect(); cur = con.cursor()
    cur.execute("select source, count(*), min(call_at), max(call_at), count(distinct phone) from calldesk.calls group by 1")
    for r in cur.fetchall():
        print("COVERAGE", r)
    out = ["CALLS"]
    cur.execute("""
      with c as (select phone, source, call_at, direction, answered, agent, status, duration_s,
                        row_number() over (partition by phone order by call_at desc) rn
                   from calldesk.calls where phone ~ '^[6-9][0-9]{9}$')
      select c.phone, c.call_at, c.source, c.direction, c.answered, c.agent, c.status, c.duration_s,
             a.n, a.n_out, a.n_ans, a.last_ans, a.last_out, a.first_at
        from c join (select phone, count(*) n, count(*) filter (where direction = 'out') n_out,
                            count(*) filter (where answered) n_ans, max(call_at) filter (where answered) last_ans,
                            max(call_at) filter (where direction = 'out') last_out, min(call_at) first_at
                       from calldesk.calls group by phone) a using (phone)
       where c.rn = 1""")
    rows = cur.fetchall(); print("CALLS phones", len(rows))
    out += ["\t".join(clean(v) for v in r) for r in rows]
    out.append("QUEUE")
    cur.execute("""
      with q as (select q.phone, q.list_date, g.name agent, q.outcome, left(q.note, 160) note, q.called_at, q.dialed_at,
                        q.unit, row_number() over (partition by q.phone order by q.list_date desc, q.id desc) rn
                   from calldesk.queue q left join calldesk.agents g on g.id = q.agent_id)
      select q.phone, q.list_date, q.agent, q.outcome, q.note, q.called_at, q.dialed_at, q.unit, a.days, a.called_days
        from q join (select phone, count(distinct list_date) days,
                            count(distinct list_date) filter (where called_at is not null or outcome is not null) called_days
                       from calldesk.queue group by phone) a using (phone)
       where q.rn = 1""")
    rows = cur.fetchall(); print("QUEUE phones", len(rows))
    out += ["\t".join(clean(v) for v in r) for r in rows]
    con.close()
    d = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); d.mkdir(parents=True, exist_ok=True)
    (d / "x.txt").write_text("\n".join(out))
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = d / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep",
                    "-in", str(k), "-out", str(d / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(d / "x.txt"), "-out",
                    str(d / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); (d / "x.txt").unlink()


if __name__ == "__main__":
    main()
