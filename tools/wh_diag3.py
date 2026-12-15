import json, os, sys, datetime as dt
sys.path.insert(0, os.getcwd())
import gofrugal as G
s = G.Session(); s.login()
m = s.s.get(f"{G.BASE}/smartreport/meta/", params={"reportId": 3434, "productId": G.PRODUCT_ID, "isShortCut": "false", "referrerProduct": "", "companyCode": "", "isHQ": "false"}, timeout=60)
j = m.json(); t = json.dumps(j)
print("META len", len(t))
for k, v in j.items(): print("K", k, len(str(v)), str(v)[:150].replace("\n", " "))
import re
for mm in re.finditer(r"(?i)transit", t): print("TRANSIT ctx", t[max(0, mm.start()-200): mm.end()+200])
day = dt.date.today()
params = {"reportId": 3434, "productId": G.PRODUCT_ID, "HQ_DEFA_ROLE_ID": s.role_id, "popup": "false", "retail": "-1", "areaCode": "-1",
          "fromdate": day.isoformat(), "todate": day.isoformat(), "referrerProduct": "", "companyCode": "", "isHQ": "false"}
body = {"groupby": None, "groupByLevel": None, "reportId": 3434, "reportname": "Current Stock (As On Date)", "productId": G.PRODUCT_ID,
        "displayLength": 1, "displayStart": 0, "advFilters": [], "advSumFilters": [], "filters": [], "sumFilters": [], "sort": [],
        "needColumns": True, "isProcedureReport": False, "invtype": 1, "dipsQry": "Shop Name : All Shop Name", "colDisplay": "", "colExport": "",
        "allFilterValue": "", "isSubGroup": False, "defaultGroupByEnabled": False, "isMultipleUse": 1, "timeFormat": "12", "isGrouped": False,
        "entireGroupBy": "", "useSessionCache": False, "isFromSetting": False, "isGridReload": True, "isProcedure": True,
        "currencyPattern": "##,##,##,##0.00", "currencyDecimal": "2", "dateFormat": "DD-MM-YYYY", "numericalDecimal": "2", "qtyDecimal": "0"}
r = s.s.post(f"{G.BASE}/smartreport/rfwDataProcess.view/reportdata", params=params, json=body, timeout=300)
t = r.text; print("RD", r.status_code, len(t))
for mm in re.finditer(r'"(?:title|name|data|mData|sTitle|colName|displayName)"\s*:\s*"([^"]{1,60})"', t): print("C", mm.group(1))
for mm in re.finditer(r"(?i)transit", t): print("TRANSIT rd", t[max(0, mm.start()-150): mm.end()+150])
