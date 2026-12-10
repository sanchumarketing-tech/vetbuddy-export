#!/usr/bin/env python3
"""On demand (10 Dec 2026): first and last bill date per unit in the VetBuddy master workbook(s).
Scans every "Master Data" .xlsx in the master's folder (not the Live Copy). Logs unit names, dates and counts only."""
import datetime as dt
import re
import sys
import zipfile
from pathlib import Path
from urllib.parse import quote

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import master_sheet as ms  # noqa: E402
import vetbuddy_sales_export as vs  # noqa: E402


def unit_of(s):
    m = re.search(r"Hospital\s*-\s*([A-Za-z ]+?)\s*\(", str(s))
    return m.group(1).strip().title() if m else (str(s).strip()[:40] or "(blank)")


def scan(path):
    z = zipfile.ZipFile(path)
    part, ss = ms._sheet_part(z), ms.shared_strings(z)
    cols, out = None, {}
    for kind, row in ms.stream_sheet(z, part):
        if kind != "row":
            continue
        if cols is None:
            hdr = {}
            for i in range(80):
                v = ms.cell_value(row, ms.col_letter(i), ss)
                if v not in (None, ""):
                    hdr[str(v).strip().lower()] = ms.col_letter(i)
            clin = hdr.get("billed clinic") or next((c for k, c in hdr.items() if "clinic" in k), None)
            cols = (hdr.get("date"), clin, hdr.get("invoice #") or next((c for k, c in hdr.items() if "invoice" in k), None))
            print("columns:", cols, [k for k in hdr if "clinic" in k or "invoice" in k])
            continue
        d = ms.cell_value(row, cols[0], ss)
        try:
            d = (ms.EPOCH + dt.timedelta(days=float(d))).date()
        except (TypeError, ValueError):
            continue
        u = unit_of(ms.cell_value(row, cols[1], ss))
        inv = ms.cell_value(row, cols[2], ss) if cols[2] else None
        o = out.setdefault(u, {"first": d, "last": d, "rows": 0, "first_inv": set(), "days": {}})
        if inv:
            o["days"].setdefault(d, set()).add(str(inv))
        o["rows"] += 1
        if d < o["first"]:
            o["first"], o["first_inv"] = d, set()
        if d == o["first"] and inv:
            o["first_inv"].add(str(inv))
        if d > o["last"]:
            o["last"] = d
    z.close()
    return out


def main():
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive = vs.sp_drive(h, vs.SP_MASTER_SITE_URL, vs.SP_MASTER_LIBRARY)
    folder = vs.SP_MASTER_PATH.strip("/").rsplit("/", 1)[0]
    r = requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(folder)}:/children?$top=999&$select=name,id,size",
                     headers=h, timeout=60)
    r.raise_for_status()
    files = [it for it in r.json()["value"] if re.search(r"vetbuddy master data", it["name"], re.I)
             and it["name"].lower().endswith(".xlsx") and "live" not in it["name"].lower()]
    print("master files:", [f"{f['name']} ({f['size'] / 1e6:.0f} MB)" for f in files])
    for f in files:
        p = vs.OUTPUT_DIR / "fb" / "m.xlsx"
        p.parent.mkdir(parents=True, exist_ok=True)
        with requests.get(f"{vs.GRAPH}/drives/{drive['id']}/items/{f['id']}/content", headers=h, stream=True, timeout=900) as resp:
            resp.raise_for_status()
            with open(p, "wb") as fh:
                for b in resp.iter_content(1 << 20):
                    fh.write(b)
        try:
            res = scan(p)
        except Exception as e:  # noqa: BLE001
            print(f"{f['name']}: could not read ({str(e)[:120]})")
            continue
        print(f"\n== {f['name']}")
        for u, o in sorted(res.items(), key=lambda kv: kv[1]["first"]):
            print(f"{u:<20} first {o['first']}  last {o['last']}  lines {o['rows']:>8}  invoices on first day {len(o['first_inv'])}")
            if "madurai" in u.lower() or "valasaravakkam" in u.lower():
                print("   first 12 billing days:", ", ".join(f"{k} ({len(v)})" for k, v in sorted(o["days"].items())[:12]))
        p.unlink()


if __name__ == "__main__":
    main()
