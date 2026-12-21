#!/usr/bin/env python3
"""21 Dec 2026: last visited clinic per phone for PawDesk, with the original names (Palavakkam is NOT renamed to Neelangarai).
Bills before 20 Dec 2025 have no clinic in the database, so it is read from the VetBuddy master workbooks into paw.old_unit (sql/75).
  python -m tools.pawdesk_old_units --check   counts only, writes nothing
  python -m tools.pawdesk_old_units --auto    only if sql/75 is in and the table is empty (every 30 minutes)
  python -m tools.pawdesk_old_units           fills paw.old_unit, then refreshes the PawDesk lists
The log prints counts only (public repo)."""
import os
import re
import sys
import tools.phone_units as pu
import requests
from urllib.parse import quote
import vetbuddy_sales_export as vs


def raw_unit(s):
    s = str(s or "").strip()
    m = re.search(r"Hospital\s*[-,]\s*([A-Za-z0-9 ]+?)\s*\(", s)
    return (m.group(1) if m else s).strip().upper()[:60]


def collect():
    pu.unit_of = raw_unit
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive = vs.sp_drive(h, vs.SP_MASTER_SITE_URL, vs.SP_MASTER_LIBRARY)
    folder = vs.SP_MASTER_PATH.strip("/").rsplit("/", 1)[0]
    r = requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(folder)}:/children?$top=999&$select=name,id,size", headers=h, timeout=60)
    r.raise_for_status()
    files = [f for f in r.json()["value"] if re.search(r"vetbuddy master data", f["name"], re.I) and f["name"].lower().endswith(".xlsx") and "live" not in f["name"].lower()]
    acc = {}
    for f in sorted(files, key=lambda f: f["name"]):
        p = vs.OUTPUT_DIR / "pu" / "m.xlsx"
        p.parent.mkdir(parents=True, exist_ok=True)
        with requests.get(f"{vs.GRAPH}/drives/{drive['id']}/items/{f['id']}/content", headers=h, stream=True, timeout=900) as resp:
            resp.raise_for_status()
            with open(p, "wb") as fh:
                for b in resp.iter_content(1 << 20):
                    fh.write(b)
        print("==", f["name"])
        pu.scan(p, acc)
        p.unlink()
    return acc


def waiting():
    """True when sql/75 has been run and paw.old_unit is still empty."""
    import psycopg
    with psycopg.connect(os.environ["SUPABASE_DB_URL"], connect_timeout=60) as con, con.cursor() as cur:
        cur.execute("select to_regclass('paw.old_unit') is not null")
        if not cur.fetchone()[0]:
            print("sql/75 has not been run yet."); return False
        cur.execute("select exists (select 1 from paw.old_unit)")
        if cur.fetchone()[0]:
            print("Already filled."); return False
    return True


def main():
    if "--auto" in sys.argv and not waiting():
        return
    acc = collect()
    n = {}
    for d, u, _ in acc.values():
        k = n.setdefault(u, [0, d, d]); k[0] += 1; k[1] = min(k[1], d); k[2] = max(k[2], d)
    for u, k in sorted(n.items(), key=lambda x: -x[1][0])[:40]:
        print("LAST CLINIC", [u, k[0], str(k[1]), str(k[2])])
    if "--check" in sys.argv:
        return
    if len(acc) < 40000:
        sys.exit("Fewer numbers than expected - nothing written.")
    import psycopg
    with psycopg.connect(os.environ["SUPABASE_DB_URL"], connect_timeout=60, options="-c statement_timeout=600000") as con, con.cursor() as cur:
        cur.execute("delete from paw.old_unit")
        with cur.copy("copy paw.old_unit (phone, clinic, last_date) from stdin") as cp:
            for p, (d, u, _) in acc.items():
                cp.write_row((p, u, d))
        cur.execute("select paw.refresh()")
        print("LOADED", len(acc), "numbers. Lists:", cur.fetchone()[0])


if __name__ == "__main__":
    main()
