"""15 Dec 2026 diagnostic: warehouse workbook (dataanalyst OneDrive) structure + Gofrugal 3434 layout. Product names / counts only."""
import base64, csv, datetime as dt, io, os, sys
import requests
sys.path.insert(0, os.getcwd())
import vetbuddy_sales_export as vs
import gofrugal as G
G_ = vs.GRAPH
tok = vs.graph_token(); h = {"Authorization": f"Bearer {tok}"}
url = os.environ["WB_URL"]
enc = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
r = requests.get(f"{G_}/shares/{enc}/driveItem", headers=h, timeout=60)
print("share", r.status_code, r.text[:300] if r.status_code >= 400 else "")
if r.status_code < 400:
    it = r.json(); d, i = it["parentReference"]["driveId"], it["id"]
    print("FILE", it["name"], it.get("size"), it["parentReference"].get("path"))
    ws = requests.get(f"{G_}/drives/{d}/items/{i}/workbook/worksheets", headers=h, timeout=120).json()
    for w in ws.get("value", []):
        u = requests.get(f"{G_}/drives/{d}/items/{i}/workbook/worksheets/{w['id']}/usedRange(valuesOnly=true)?$select=address,rowCount,columnCount", headers=h, timeout=120).json()
        print("SHEET", w["name"], w.get("visibility"), u.get("address"), u.get("rowCount"), u.get("columnCount"))
        pv = requests.get(f"{G_}/drives/{d}/items/{i}/workbook/worksheets/{w['id']}/pivotTables", headers=h, timeout=60).json()
        if pv.get("value"): print("  pivots", [p["name"] for p in pv["value"]])
        if "paste" in w["name"].lower():
            v = requests.get(f"{G_}/drives/{d}/items/{i}/workbook/worksheets/{w['id']}/range(address='A1:Z12')", headers=h, timeout=120).json()
            for row in v.get("values", []): print("  DP", [str(x)[:40] for x in row])
            f = requests.get(f"{G_}/drives/{d}/items/{i}/workbook/worksheets/{w['id']}/range(address='A1:Z4')?$select=formulas", headers=h, timeout=120).json()
            for row in f.get("formulas", []): print("  DPF", [str(x)[:40] for x in row])
    tb = requests.get(f"{G_}/drives/{d}/items/{i}/workbook/tables", headers=h, timeout=60).json()
    print("tables", [(t["name"]) for t in tb.get("value", [])])
s = G.Session(); s.login()
m = s.s.get(f"{G.BASE}/smartreport/meta/", params={"reportId": 3434, "productId": G.PRODUCT_ID, "isShortCut": "false", "referrerProduct": "", "companyCode": "", "isHQ": "false"}, timeout=60)
try:
    j = m.json(); print("META", {k: (str(v)[:200]) for k, v in j.items()} if isinstance(j, dict) else str(j)[:500])
except ValueError: print("meta", m.status_code, m.text[:200])
t = dt.date.today()
txt = s.export_csv((3434, "Stock"), t, t)
rows = list(csv.reader(io.StringIO(txt)))
print("3434 rows", len(rows))
for k, row in enumerate(rows[:6]): print("R", k, row[:60])
hi = next((k for k, row in enumerate(rows[:20]) if any("outlet" in c.lower() for c in row)), 3)
hd = rows[hi]
from collections import Counter
for c in hd:
    if any(x in c.lower() for x in ("outlet", "status", "type", "transit")):
        k = hd.index(c); print("COL", c, Counter(r[k] for r in rows[hi+1:] if len(r) > k).most_common(25))
