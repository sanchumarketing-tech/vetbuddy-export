import csv, io, json, os, sys, datetime as dt
from collections import Counter
sys.path.insert(0, os.getcwd())
import gofrugal as G
s = G.Session(); s.login()
RID = 30000005
m = s.s.get(f"{G.BASE}/smartreport/meta/", params={"reportId": RID, "productId": G.PRODUCT_ID, "isShortCut": "false", "referrerProduct": "", "companyCode": "", "isHQ": "false"}, timeout=60)
try:
    j = m.json()
    for k in ("reportName", "filtersList", "dateFilter", "paramCheckList", "parameterList", "procedureReport", "baseDateFilterName", "colCount", "isProcedureReport"):
        print("K", k, str(j.get(k))[:300])
    print("FILTERS", [(f.get("title"), f.get("zname"), f.get("type")) for f in j.get("filters", [])])
    name = j.get("reportName") or "Intransit"
except ValueError:
    print("meta", m.status_code, m.text[:300]); name = "Intransit"
for d_from in (dt.date(2026, 12, 1), dt.date(2026, 12, 14)):
    try:
        txt = s.export_csv((RID, name), d_from, dt.date.today())
    except Exception as e:  # noqa
        print("EXPORT FAIL", d_from, str(e)[:300]); continue
    rows = list(csv.reader(io.StringIO(txt)))
    print("FROM", d_from, "rows", len(rows))
    for k, r in enumerate(rows[:5]): print("R", k, r[:40])
    hi = next((k for k, r in enumerate(rows[:15]) if len([c for c in r if c.strip()]) > 4), 3)
    h = rows[hi]
    for c in h:
        cl = c.lower()
        if any(x in cl for x in ("outlet", "from", "to ", "status", "type", "branch", "shop", "dest", "source")):
            k = h.index(c); print("COL", c, Counter(r[k] for r in rows[hi+1:] if len(r) > k).most_common(20))
    ki = next((h.index(c) for c in h if c.lower().startswith("item name")), None)
    if ki is not None: print("ADVAMUN rows", [r[:len(h)] for r in rows[hi+1:] if len(r) > ki and r[ki].startswith("ADVAMUN")][:5])
