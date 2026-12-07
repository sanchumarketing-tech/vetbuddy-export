#!/usr/bin/env python3
"""Read-only timing test of sql/64 backend_mis body (counts only, no phones)."""
import sys, time, json, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
src = (Path(__file__).resolve().parent.parent / "sql/64_backend_mis.sql").read_text()
body = src[src.index("  with k as ("):src.index(") into res;") + 1]
con = vs.connect(); cur = con.cursor()
cur.execute("set statement_timeout = '300s'")
for a, b in [("2026-11-29", "2026-12-05"), ("2026-12-06", "2026-12-06")]:
    q = body.replace("p_from", f"date '{a}'").replace("p_to", f"date '{b}'")
    t = time.time()
    try:
        cur.execute(q); r = cur.fetchone()[0]
        if isinstance(r, str): r = json.loads(r)
        agg = r["agg"]; s = lambda i: sum(x[i] for x in agg)
        print(f"{a}..{b}: {time.time()-t:.1f}s  agg rows {len(agg)}  missed {len(r['missed'])}  visits {len(r['visits'])}  size {len(json.dumps(r))//1024} KB")
        print("  in", s(3), "ans", s(4), "missed", s(5), "busy", s(6), "actual", s(7), "| out", s(23), "conn", s(24), "talk h", round(s(25)/3600), "| vis in", s(21), "out", s(26), "rev", s(22)+s(27))
        print("  slabs busy", [s(i) for i in range(8, 14)], "actual", [s(i) for i in range(14, 20)])
    except Exception as e:
        con.rollback(); print("ERROR", str(e).split("\n")[0][:300], f"{time.time()-t:.1f}s")
