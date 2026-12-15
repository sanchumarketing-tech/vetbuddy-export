"""Diagnostic 2: 3434 full column list, DATA_PASTE values + 3434 CSV (as on DAY) encrypted for local analysis."""
import base64, datetime as dt, json, os, subprocess, sys
from pathlib import Path
import requests
sys.path.insert(0, os.getcwd())
import vetbuddy_sales_export as vs
import gofrugal as G
out = Path(os.environ["OUTPUT_DIR"]); out.mkdir(parents=True, exist_ok=True)
tok = vs.graph_token(); h = {"Authorization": f"Bearer {tok}"}
enc = "u!" + base64.urlsafe_b64encode(os.environ["WB_URL"].encode()).decode().rstrip("=")
it = requests.get(f"{vs.GRAPH}/shares/{enc}/driveItem", headers=h, timeout=60).json()
d, i = it["parentReference"]["driveId"], it["id"]
v = requests.get(f"{vs.GRAPH}/drives/{d}/items/{i}/workbook/worksheets/DATA_PASTE/range(address='A1:AJ1400')?$select=values,formulas", headers=h, timeout=300).json()
(out / "dp.json").write_text(json.dumps(v))
r = requests.get(f"{vs.GRAPH}/drives/{d}/items/{i}/content", headers=h, timeout=300); (out / "wb.xlsx").write_bytes(r.content)
s = G.Session(); s.login()
day = dt.date.fromisoformat(os.environ["DAY"])
params = {"reportId": 3434, "productId": G.PRODUCT_ID, "HQ_DEFA_ROLE_ID": s.role_id, "popup": "false", "retail": "-1", "areaCode": "-1",
          "fromdate": day.isoformat(), "todate": day.isoformat(), "referrerProduct": "", "companyCode": "", "isHQ": "false"}
body = {"groupby": None, "groupByLevel": None, "reportId": 3434, "reportname": "Current Stock (As On Date)", "productId": G.PRODUCT_ID,
        "displayLength": 2, "displayStart": 0, "advFilters": [], "advSumFilters": [], "filters": [], "sumFilters": [], "sort": [],
        "needColumns": True, "isProcedureReport": False, "invtype": 1, "isGridReload": True, "isProcedure": True}
rr = s.s.post(f"{G.BASE}/smartreport/rfwDataProcess.view/reportdata", params=params, json=body, timeout=300)
try:
    j = rr.json(); (out / "cols.json").write_text(json.dumps(j)[:200000])
    print("reportdata keys", list(j)[:30])
except ValueError:
    print("reportdata", rr.status_code, rr.text[:300])
txt = s.export_csv((3434, "Current Stock (As On Date)"), day, day); (out / "gf3434.csv").write_text(txt)
print("csv lines", txt.count("\n"))
files = [str(out / f) for f in ("dp.json", "wb.xlsx", "cols.json", "gf3434.csv") if (out / f).exists()]
subprocess.run(["zip", "-q", "-j", str(out / "p.zip")] + files, check=True)
k = out / "k.txt"; k.write_bytes(os.urandom(32).hex().encode())
subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", "tools/export_pub.pem", "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(out / "key.enc")], check=True)
subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(out / "p.zip"), "-out", str(out / "export.bin"), "-pass", f"file:{k}"], check=True)
