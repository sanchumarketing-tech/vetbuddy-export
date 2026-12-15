import json, os, sys
sys.path.insert(0, os.getcwd())
import gofrugal as G
s = G.Session(); s.login()
for rid in (30000005,):
    j = s.s.get(f"{G.BASE}/smartreport/meta/", params={"reportId": rid, "productId": G.PRODUCT_ID, "isShortCut": "false", "referrerProduct": "", "companyCode": "", "isHQ": "false"}, timeout=60).json()
    for c in j.get("columns", []):
        print("COL", rid, c.get("title"), "|", c.get("colType"), "| hidden:", c.get("hidden", c.get("isHidden")), "| vis:", c.get("visible"), "| keys:", ",".join(k for k, v in c.items() if v not in (None, "", False, 0))[:200])
    print("ZC", [z.get("defaultTitle") for z in j.get("zColumns", [])])
