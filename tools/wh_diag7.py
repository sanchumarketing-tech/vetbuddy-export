import os, sys
sys.path.insert(0, os.getcwd())
import gofrugal as G
s = G.Session(); s.login()
ids = list(range(30000001, 30000041)) + list(range(3400, 3480)) + list(range(3100, 3140)) + list(range(3200, 3240))
for rid in ids:
    try:
        j = s.s.get(f"{G.BASE}/smartreport/meta/", params={"reportId": rid, "productId": G.PRODUCT_ID, "isShortCut": "false", "referrerProduct": "", "companyCode": "", "isHQ": "false"}, timeout=30).json()
        n = j.get("reportName")
        if n: print("R", rid, n, "| cols", [c.get("title") for c in j.get("columns", [])][:25] if any(w in n.lower() for w in ("transfer", "transit", "receipt", "stock in", "grn", "pending", "dn")) else "")
    except Exception:
        pass
